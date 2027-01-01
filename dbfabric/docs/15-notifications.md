# Notifications

Send an email when a migration finishes or fails, or when somebody changes something.

Only Admins can open this section.

## Choose who hears about what

1. Open **Notifications**.
2. Enter the email address of a recipient, and tick what this person should hear about.
3. Press **Add a recipient** for the next one.
4. Choose how the emails are sent. See the next part.
5. Press **Send a test email**, and check that it arrives.
6. Tick **Send email notifications** and press **Save settings**.

![Choosing what each recipient hears about](img/notifications.png)

| Activity | Who usually needs it |
| --- | --- |
| A migration finishes | People who wait for the data. Leave it off for migrations that run often |
| A migration fails, its check finds a problem, or a live sync stops working | Whoever can repair it. At least one person should have this |
| A migration is stopped | The same |
| An API endpoint fails | The same. At most one email an hour for each endpoint |
| A connection, migration, endpoint, key or user is changed | Admins who want to follow changes |

Successful API calls are never emailed, because there could be thousands.

## Choose how emails are sent

**DB Fabric** is offered only in the hosted service. We send the emails, and you have nothing to set up. Recipients have to be users of your organisation.

**Mail server (SMTP)** uses your own:

1. Enter the server, the port and the encryption. Most servers use port 587 with STARTTLS, or 465 with TLS. Many cloud providers block port 25.
2. Enter the user name and password.
3. Under **Send from**, enter an address that the server lets you use.

**Microsoft 365** is for companies whose mailboxes are there, because Microsoft is phasing out signing in to its mail server with a password:

1. In the Microsoft Entra admin center, open **App registrations** and create an app, or use the one for [single sign-on](13-entra-id.md).
2. Under **API permissions**, add the Microsoft Graph **application** permission `Mail.Send` and grant admin consent. This lets the app send as any mailbox in your company. Your Exchange administrator can [limit it to one mailbox](https://learn.microsoft.com/exchange/permissions-exo/application-rbac).
3. Under **Certificates & secrets**, create a client secret and copy its value.
4. In DB Fabric, enter the tenant ID, the client ID, the secret, and the mailbox to send from.

## Choose what the emails contain

Error messages from a database can contain values from your rows. Untick **Include the database's error message** if emails must not hold any data.

## Look after it

- **Sent emails** shows each email and whether it was sent. If your mail server is down, the app tries again for about two and a half hours.
- If an email was sent but didn't arrive, look in the spam folder.
- Update the recipients when somebody changes jobs or leaves.
- A mail server that doesn't work never holds up a migration or an API call.
