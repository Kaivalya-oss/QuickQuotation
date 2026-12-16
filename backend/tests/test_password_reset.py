"""Forgotten passwords: the emailed link, what it changes, and what it must not give away."""
import asyncio
import re
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from qq import mail
from qq.admin.bootstrap import BootstrapError, reset_platform_admin_password
from qq.control.db import control_sessionmaker
from qq.control.models import PasswordReset, UserAccount
from qq.jobs import cleanup
from qq.security import now
from qq.showroom import password_reset
from qq.showroom.password_reset import finish_sending
from tests.conftest import PASSWORD, H, add_member, make_tenant, make_user
from tests.test_admin_auth import EMAIL, A, create_admin
from tests.test_showroom_auth import S, login

R = f"{S}/auth/password-reset"
NEW = "a-brand-new-password-42"


async def ask(showroom, email):
    r = await showroom.post(R, json={"email": email})
    await finish_sending()
    return r


def links() -> list[str]:
    return re.findall(r"reset-password\?token=(\S+)", "\n".join(m.text for m in mail.SENT))


async def member() -> UserAccount:
    user, tenant = await make_user(), await make_tenant()
    await add_member(tenant, user)
    return user


async def confirm(showroom, token, password=NEW):
    return await showroom.post(f"{R}/confirm", json={"token": token, "password": password})


async def sign_in(showroom, email, password):
    return (await showroom.post(f"{S}/auth/login", json={"email": email, "password": password})).status_code


async def test_the_link_changes_the_password_once_and_signs_out_everywhere(showroom):
    user = await member()
    old = await login(showroom, user)
    for _ in range(6):
        await sign_in(showroom, user.email, "wrong-password-123")  # locked out, which is when people ask
    assert (await ask(showroom, user.email.upper())).status_code == 202
    assert mail.SENT[0].to == user.email and len(links()) == 1
    # A refused password doesn't use the link up.
    assert (await confirm(showroom, links()[0], "short")).status_code == 422
    assert (await confirm(showroom, links()[0])).status_code == 200
    assert (await showroom.get(f"{S}/me", headers=H(old["access_token"]))).status_code == 401
    assert (await showroom.post(f"{S}/auth/refresh", json={"refresh_token": old["refresh_token"]})).status_code == 401
    assert await sign_in(showroom, user.email, PASSWORD) == 401 and await sign_in(showroom, user.email, NEW) == 200
    assert "password was changed" in mail.SENT[-1].subject and mail.SENT[-1].to == user.email
    r = await confirm(showroom, links()[0], "another-password-43")
    assert r.status_code == 400 and r.json()["error"]["code"] == "RESET_LINK_INVALID"


async def test_the_answer_never_says_whether_an_account_exists(showroom):
    user, off = await member(), await make_user(status="DISABLED")
    answers = {(r.status_code, r.text) for r in [await ask(showroom, e) for e in
                                                 (user.email, off.email, "nobody@example.com")]}
    assert len(answers) == 1 and [m.to for m in mail.SENT] == [user.email]


async def test_three_open_links_at_most_and_any_of_them_works(showroom):
    user = await member()
    await asyncio.gather(*(showroom.post(R, json={"email": user.email}) for _ in range(6)))
    await finish_sending()
    assert len(links()) == 3
    assert (await confirm(showroom, links()[0])).status_code == 200  # asking again didn't cancel it
    for other in links()[1:]:  # using one ends the others
        assert (await confirm(showroom, other)).status_code == 400


async def test_using_one_link_twice_at_once_changes_it_once(showroom):
    user = await member()
    await ask(showroom, user.email)
    codes = [r.status_code for r in await asyncio.gather(*(confirm(showroom, links()[0], f"new-password-number-{n}")
                                                           for n in range(4)))]
    assert sorted(codes) == [200, 400, 400, 400]


async def test_expired_links_are_refused_and_cleaned_up(showroom):
    user = await member()
    await ask(showroom, user.email)
    async with control_sessionmaker()() as s:
        await s.execute(update(PasswordReset).values(expires_at=now() - timedelta(seconds=1)))
        await s.commit()
    assert (await confirm(showroom, links()[0])).status_code == 400
    assert await sign_in(showroom, user.email, PASSWORD) == 200
    await cleanup.run_once()
    async with control_sessionmaker()() as s:
        assert (await s.execute(select(func.count()).select_from(PasswordReset))).scalar_one() == 0


async def test_a_link_that_couldnt_be_sent_doesnt_count(showroom, monkeypatch):
    user = await member()

    async def down(_):
        raise OSError("no mail server")

    monkeypatch.setattr(password_reset, "RETRY_AFTER", (0, 0))
    with monkeypatch.context() as broken:
        broken.setattr(mail, "send", down)
        for _ in range(4):
            assert (await ask(showroom, user.email)).status_code == 202
    await ask(showroom, user.email)
    assert len(links()) == 1


async def test_a_brief_mail_fault_is_retried(showroom, monkeypatch):
    user, send, tries = await member(), mail.send, []

    async def flaky(message):
        tries.append(message)
        if len(tries) < 3:
            raise OSError("no mail server")
        await send(message)

    monkeypatch.setattr(password_reset, "RETRY_AFTER", (0, 0))
    monkeypatch.setattr(mail, "send", flaky)
    await ask(showroom, user.email)
    assert len(tries) == 3 and len(links()) == 1
    assert (await confirm(showroom, links()[0])).status_code == 200


async def test_one_address_cant_ask_without_end(showroom):
    codes = [(await ask(showroom, f"guess{n}@example.com")).status_code for n in range(32)]
    assert codes == [202] * 30 + [429] * 2
    user = await member()
    assert await sign_in(showroom, user.email, PASSWORD) == 200  # signing in has its own limit


async def test_the_admins_password_is_reset_on_the_server_console(admin):
    async with control_sessionmaker()() as s:
        with pytest.raises(BootstrapError):
            await reset_platform_admin_password(s, NEW)
    await create_admin()
    async with control_sessionmaker()() as s:
        assert await reset_platform_admin_password(s, NEW) == EMAIL
    for password, code in ((PASSWORD, 401), (NEW, 200)):
        assert (await admin.post(f"{A}/auth/login", json={"email": EMAIL, "password": password})).status_code == code
