# Get started

Sign in, learn what each section is for, and copy your first table.

## What DB Fabric does

- **Migrations** copy tables from one database to another, also between different engines. You choose the tables, the columns and the rows.
- **API endpoints** let other applications read or change data in a database through an address you define, with the answer in the shape you design.

## Sign in

1. Open the address you were given. In the hosted service it looks like `https://app.example.com/o/your-company`.
2. Enter your user name and password. If your company uses single sign-on, press the Microsoft button, or enter your Windows user name and password.
3. If you got a temporary password, choose your own when the app asks for it. It needs at least 10 characters.

If you forgot your password, ask an admin to reset it. In the hosted service, the sign-in page can also email you a link.

## What each section is for

| Section | Use it to | Who can use it |
| --- | --- | --- |
| [Overview](02-overview.md) | See how your databases, migrations and endpoints are connected | Everyone |
| [Databases](03-databases.md) | Connect databases and look at their tables | Everyone looks, Maintainers and Admins change |
| [Migrations](04-migrations.md) | Copy data once, on a schedule or live | Everyone looks, Maintainers and Admins change |
| [API endpoints](08-api-endpoints.md) | Define the addresses that applications call | Everyone looks, Maintainers and Admins change |
| [API keys](09-api-keys.md) | Decide which application may call what | Everyone looks, Maintainers and Admins change |
| [Activity](11-activity.md) | See every run and every API call | Everyone |
| [API documentation](10-api-documentation.md) | Give developers the description of your APIs | Everyone, and developers without an account |
| [Users and sign-in](12-users-and-roles.md) | Add people, choose roles, turn on single sign-on | Admins |
| [Notifications](15-notifications.md) | Send emails when something finishes or fails | Admins |
| [Audit log](16-audit-log.md) | See who did what | Admins |
| [Settings](17-settings.md) | Make backups, and allow websites to call your APIs | Admins |
| [Plan and usage](19-plan-and-usage.md) | See your limits and change your plan. Hosted service only | Admins |
| [Your profile](18-your-profile.md) | Change your details and password | Everyone |

## Copy your first table

You need a Maintainer or Admin role, and two databases. Use test data the first time.

1. Open **Databases** and press **Connect a database**. Choose the type, fill in the form, press **Test connection**, then **Connect**. Do this for the source and for the target.
2. Open the source and press **Copy data from here**.
3. Under **Copy into**, choose the target.
4. Tick a table. Its columns are matched for you.
5. Press **Check the plan**. It tells you what would go wrong before anything is written.
6. Press **Save migration**, then **Run now**.
7. When the run has finished, open the target under **Databases** and look at the rows.

## Create your first API

1. Open **API endpoints** and press **Create an endpoint**.
2. Keep **Read records**, enter an address such as `/customers`, and choose a database and a table.
3. Press **Send request** under **Try it** to see the answer.
4. Press **Create endpoint**.
5. Open **API keys**, press **Create a key**, and copy the key.
6. Call the endpoint from your application:

```bash
curl https://YOUR-ADDRESS/api/customers -H 'X-API-Key: YOUR_KEY'
```

In the hosted service, `YOUR-ADDRESS` includes the name of your organisation, such as `app.example.com/o/your-company`.

## What to set up next

1. [Add your colleagues](12-users-and-roles.md) with the smallest role that lets them do their work.
2. [Turn on notifications](15-notifications.md), so that somebody hears about a failed run.
3. [Download a backup](17-settings.md) and keep it somewhere else.
