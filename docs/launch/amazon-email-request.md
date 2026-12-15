# Amazon SES: production access request

Where: Amazon SES (region Asia Pacific, Mumbai) → Account dashboard → Request production access.
Send it only when the website is online and the domain shows as **Verified**. Replace everything in [brackets].

| Field | Answer |
|---|---|
| Mail type | Transactional |
| Website URL | https://[your address] |
| Additional contacts | [your email] |
| Preferred language | English |

If there is a box to describe your use, paste this:

> QuickQuotation (https://[your address]) is a subscription service for motorcycle showrooms in India. Showroom staff use it to prepare vehicle quotations and follow up enquiries.
>
> We send only these emails:
> 1. A quotation (PDF) that a staff member sends to a customer who asked for it.
> 2. One reminder before that customer's quotation expires, and one the day before a test ride they booked (another only if the date is changed). Showrooms must switch these on, and they are sent only between 9 AM and 9 PM India time.
> 3. Account emails to the showrooms themselves: staff invitations and subscription notices.
>
> Recipients: customers give their email address to the showroom in person or by phone when asking for a quotation. We do not buy, rent or import mailing lists, and we send no newsletters or promotional campaigns.
>
> Opting out: every automatic reminder contains a link that stops further reminders, and also a List-Unsubscribe header. Our system checks this before each reminder is sent. Staff can also switch reminders off for a customer.
>
> Bounces and complaints: we use the SES account-level suppression list for both bounces and complaints, and will review the SES reputation dashboard every week. Addresses that bounce are corrected with the showroom or no longer used.
>
> Volume: we are launching with [number] showrooms and expect about [number] emails a day in the first months. Our software also enforces a monthly email limit for each showroom.
>
> We send from our own verified domain with DKIM, SPF and DMARC set up.

## Make these true before you send it

1. **Suppression list:** SES → Suppression list → Account-level settings → switched on for **Bounces and complaints**.
2. **SPF and DMARC:** all the DNS records Amazon lists are in place, including the custom MAIL FROM domain and `_dmarc`.
3. **Volume:** put your own honest numbers. As a ceiling, the Basic plan allows 500 emails a month for each showroom (about 16 a day), Intermediate 1,500 and Advanced 4,000. Expect far fewer at first.
4. **Opt-out:** real sending is connected and a test reminder's stop link works.
5. **Website:** online, with your real contact details and the privacy policy.

If Amazon asks a follow-up question, send it to me and I'll help you answer.
