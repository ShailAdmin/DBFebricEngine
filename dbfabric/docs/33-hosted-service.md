# Run the hosted service
<!-- operator -->

Offer DB Fabric to other organisations from one server.

Each customer gets an address such as `https://app.example.com/o/meera-textiles`, with its own users, connections, migrations, APIs, keys and settings. You manage the customers, and you can't see their data.

## Try it first

Without a domain or a mail account:

```bash
sudo deploy/install.sh --saas --test
```

This opens port 8090, and anybody who can reach it can sign up without confirming an email address. Use test data only.

## Set it up for real customers

1. Install it with HTTPS. See [Turn on HTTPS](31-https.md).
2. Open `https://app.example.com/operator`, enter the setup code that the installer printed, and create your operator account.
3. Open **Service settings** and go through it from top to bottom. See the next part.
4. Open **Plans** and check the prices and limits. The ones it starts with are proposals.
5. Sign up once yourself at `/signup`, to see what a customer sees.

## Service settings

| Setting | What to enter |
| --- | --- |
| **Who can sign up** | **Open**, **With your approval** or **Closed**. Start with approval |
| **New customers confirm their email address** | Keep this on, except for a test |
| **Address of this service** | Such as `https://app.example.com`. It is used in emails |
| **Support email address** and **phone** | Shown to customers. Requests are sent to the email address too |
| **Terms of service** and **Privacy policy** | Links to the pages on your website |
| **Outgoing IP address of this server** | Customers allow it in their firewall. In AWS, use an Elastic IP so that it never changes |
| **Days that everything keeps working after a plan ends** | 7 at first |
| **Websites that may send messages here** | Your website's address, for its contact form |
| **Mail account** | SMTP or Microsoft 365, as under [Notifications](15-notifications.md). Press the button to send a test |

Sign-up and forgotten passwords need the mail account.

## Sign-up together with Compliance and Security

With both apps on one server, the sign-up page asks what the customer wants to use: **DB Fabric**, **Compliance and Security** or **both**. The installers link the two apps by themselves. Each app keeps its own customers, plans and settings.

- A product can be chosen only while its own service settings take sign-ups. Otherwise it says that sign-up is not open yet.
- **With your approval** counts for each app on its own, so approve a customer who chose both in both.
- If you turned off confirming email addresses here, a new customer always waits for your approval in Compliance and Security.
- The password is the same at first. After that, each app has its own.

The link is in `/etc/info-solution-link.env`. Run both installers again after you change a port or an address.

## Operators

Under **Operators**, add the people in your company who run the service. Each gets a temporary password. Every operator can do everything here. Delete an operator who leaves on the same day.

## What customers can't reach

Connections to private addresses, to this server and to the cloud's internal addresses are refused by the app, and again by a firewall rule if `nftables` is installed. Customers can't use files on the server as databases.

To allow an internal network, set `DBFABRIC_ALLOW_NETWORKS` in `/etc/dbfabric-saas.env` and restart the service. **Every customer can then reach that network.**

Next, read [Customers, plans and payments](34-customers.md).
