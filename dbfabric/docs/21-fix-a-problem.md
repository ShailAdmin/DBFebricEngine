# Fix a problem

Find out what went wrong, and what to do about it.

## Signing in

| Problem | What to do |
| --- | --- |
| The password is refused | Check capital letters. Ask an Admin to press **Reset password**. In the hosted service you can also use **Forgot your password?** |
| It says to wait 15 minutes | There were too many wrong tries. Wait, then try again |
| A section is missing from the menu | Your role doesn't include it. See [Users and roles](12-users-and-roles.md) |

## Connecting a database

| Problem | What to do |
| --- | --- |
| It takes long and then fails | A firewall is in the way. Allow the address that DB Fabric connects from, and check the port |
| The user name or password is refused | Try the same details in another program. Some databases also limit from where a user can sign in |
| The name of the server is not found | Check the host name for spaces and typing errors. Don't enter `https://` |
| Something about a certificate | Paste the CA certificate of your provider, and use the host name from its console, not an IP address |
| The hosted service refuses a private address | It can only reach databases with a public address. Install DB Fabric on your own network for the others |
| No tables are listed | The user may not read them, or they are in another schema |

## Migrations

| Problem | What to do |
| --- | --- |
| A value doesn't fit | The message names the row and the column. Choose a longer text or another type in the mapping, or correct the row in the source |
| A key exists already | The table is set to **Keep them and add**. Choose **Update or add** |
| A column needs a value | The target column can't be empty. Match it with a source column, or use **If empty, write** |
| The check finds differences | Look whether another program wrote to one of the databases during the run. If not, run it again |
| New rows are not copied | The column that shows what changed may be empty or not set for them. Press **Copy everything again** |
| A run was skipped | The one before was still going. Run it less often, or copy only changed rows |

## API calls

| Status | What to do |
| --- | --- |
| 401 | Send the key in the `X-API-Key` header. Check that it hasn't ended or been revoked |
| 403 | The key may not call this endpoint. Press **Change** on the key. For endpoints that change data, see [API keys](09-api-keys.md) |
| 404 | Check the address, including `/api`, and that the endpoint is turned on. It is also the answer when no record matches |
| 405 | The endpoint expects another method, such as POST instead of GET |
| 429 | The key is over its limit. Wait, or raise the limit. In the hosted service, also look at **Plan and usage** |
| 502 | The database doesn't answer or is too slow. Press **Check** on the database, and add an index on the columns that are searched |
| The browser says that CORS blocked it | Allow the website under [Settings](17-settings.md) |

## Emails

If a notification doesn't arrive, open **Notifications**, then **Sent emails**. If it says sent, look in the spam folder. If it says failed, the message there says why.

## Ask for help

Say what you did, when it happened, and the exact message. Don't send passwords or API keys. In the hosted service, the contact details are under **Plan and usage**.

## Look after the app

| How often | What to do |
| --- | --- |
| Every day | Look at the [Overview](02-overview.md), or let a [notification](15-notifications.md) tell you about failures |
| Every month | [Download a backup](17-settings.md). Look through the [audit log](16-audit-log.md), the users and the API keys |
| When someone leaves | Turn off the account the same day, and replace the keys the person knew |
| Before a secret ends | Renew the client secrets for Entra ID and Microsoft 365, and API keys with a last day |
| After a database password changes | Change it under [Databases](03-databases.md) at the same time |
