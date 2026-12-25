# Putting QuickQuotation online

One small Amazon Lightsail server in Mumbai runs everything. `example.in` below stands for your own web address.

| | Address |
|---|---|
| Website | `https://example.in` |
| The showrooms' app | `https://app.example.in` |
| Your admin app | `https://admin.example.in` |

## Before you start

- [ ] The web address is ready: bought, or a free one from [DuckDNS](https://www.duckdns.org) such as
      `quickquotation.duckdns.org`.
- [ ] The Amazon account is open, with two-step sign-in switched on.
- [ ] A Gmail account sends the emails. In its Google account, switch on 2-Step Verification, then make an **app
      password** (myaccount.google.com/apppasswords). You type it into the server yourself in step 5. Gmail allows
      about 500 emails a day. With a bought web address you can move to Amazon's email service later
      ([amazon-email-request.md](amazon-email-request.md)).

## 1. Create the server (you, about 10 minutes)

On the [Lightsail page](https://lightsail.aws.amazon.com):

1. **Create instance** → region **Mumbai**, **Linux**, **OS only**, **Ubuntu 24.04**, the **2 GB** plan with a public
   IPv4 address. Name it `quickquotation`.
2. **Networking** → create a **static IP** and attach it to the server.
3. In the same place, under **IPv4 firewall**: keep SSH (22) and HTTP (80), and add **HTTPS (443)**. Nothing else.
   Turn **IPv6 off**.
4. **Account → SSH keys** → download the Mumbai key. Keep it private.

## 2. Create the backup storage (you, about 5 minutes)

1. Lightsail → **Storage** → **Create bucket**, Mumbai, the smallest plan. Keep it **private** and leave versioning
   **off** (with it on, deleted customers would stay in old copies).
2. In the bucket → **Permissions** → **Access keys** → create one. Keep both parts for step 5.

## 3. Point the web address at the server (you, about 5 minutes)

With DuckDNS, type the server's static IP into **current ip** and press **update ip**. That covers `app` and `admin` too.

With a bought address, go to where you bought it and add four **A** records, all with the server's static IP. Add no AAAA records.

| Name | Type |
|---|---|
| `@` | A |
| `www` | A |
| `app` | A |
| `admin` | A |

## 4. Copy the app to the server

In PowerShell on your computer, in the `QuickQuotation` folder. Replace `KEY.pem` and `SERVER-IP`.

```powershell
git archive --format=tar.gz -o ../quickquotation.tar.gz main
```
```powershell
scp -i KEY.pem ../quickquotation.tar.gz ubuntu@SERVER-IP:
```
```powershell
ssh -i KEY.pem ubuntu@SERVER-IP
```

Then, on the server:

```bash
mkdir -p ~/quickquotation && tar -xzf quickquotation.tar.gz -C ~/quickquotation
sudo ~/quickquotation/deploy/server.sh prepare
```

`prepare` takes a few minutes. If it says the system needs a restart, run `sudo reboot` and sign in again.

## 5. Set it up and start it

```bash
sudo qq configure        # asks for the web address, email and backup details; you type the keys yourself
sudo qq recovery-sheet   # shows four values
sudo qq deploy           # the first time takes several minutes
sudo qq create-admin     # your own sign-in for the admin app
```

**Keep the four values from `recovery-sheet` somewhere safe, away from the server** (a password manager, or on paper).
With them everything can be rebuilt. Without them, nobody can read the backups, not even you.

Then open `https://admin.example.in`, sign in, set up two-step verification and save your recovery codes.

## 6. Check it before inviting anyone

- [ ] `sudo qq status` shows everything running and a recent backup.
- [ ] `sudo qq test-backup` says the backup reads back correctly.
- [ ] Create a test showroom with your own second email address. The invitation arrives.
- [ ] Make a quotation, open its PDF, and email it to yourself.
- [ ] Open the app on a phone.
- [ ] Close the test showroom in the admin app.

## Day to day

| You want to… | Run on the server |
|---|---|
| See that all is well | `sudo qq status` |
| See what went wrong | `sudo qq logs` or `sudo qq logs api` |
| Back up now | `sudo qq backup` |
| Go back to an earlier backup | `sudo qq backups`, then `sudo qq restore ID` |
| Get back in after forgetting the admin password | `sudo qq reset-admin-password` |
| Get back in after losing your phone and recovery codes | `sudo qq reset-admin-mfa` |
| Connect a showroom that keeps its own database (or after they change a password or address) | `sudo qq connect-database` |
| Install a new version | step 4 without `prepare` (first run `rm -rf ~/quickquotation`), then `sudo qq deploy` |

Backups run every 6 hours and are kept for 30 days. Once a week the latest one is read back as a test. If a backup or
that test fails, you get an email. Security updates install themselves, and the server restarts at 3 am if one needs it.

**After going back to a backup:** a customer who was deleted after that backup is there again. Delete them again.

**Showrooms that keep their own database:** our backups don't include their records, only their sign-ins and PDF files.
If their database stops, only that showroom stops. If an update can't reach it, that showroom is paused and updated once
it answers again. After an update, check the admin app for "The customer's database can't be used".

## If the server is lost

Create a new server (steps 1, 3, 4 and `prepare`), then run `sudo qq recover` instead of step 5 and enter the four
values from your recovery sheet. At most the last 6 hours of work are lost.

## Limits to know about

- **It is one server.** If it fails, the app is down until it is fixed or rebuilt.
- **Nobody is told if the whole server is down.** Set up a free uptime checker on `https://app.example.in/health`.
- **WhatsApp isn't connected yet.** The app says so if someone tries to use it.
- The website shows "coming soon" until the yellow blanks in `website/` are filled in.
