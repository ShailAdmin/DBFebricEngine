# Settings

Back up the app, and choose which websites may call your APIs.

Only Admins can open this section.

## What a backup holds

A backup holds the settings of DB Fabric: accounts, connections with their passwords, migrations, endpoints, API keys and history. **It doesn't hold the data in your databases.** Back those up separately.

## Download a backup

1. Open **Settings** and press **Download a backup**.
2. Choose a password of at least 10 characters and write it down. Without it, nobody can open the file.
3. Press **Download**, and keep the file somewhere other than this server.

Do this once a month, and after large changes. The app also makes a backup by itself once a day and before each update that changes its settings. It keeps the newest 7 and 5 of these, but they are on the same disk as the app and are lost with it.

## Restore a backup

1. Press **Restore** next to a backup in the list, or **Restore from a file** for a downloaded one.
2. Read what will be replaced and confirm.
3. Sign in again. Everyone is signed out.

Everything goes back to how it was when the backup was made. A copy of the current settings is kept in the list, so you can undo this. To move to a new server, install DB Fabric there, create an account, and restore the file.

Try this once before you need it.

## Allow a website to call your APIs

Browsers stop a web page from reading an API on another address, unless that API allows it. If a page on your website calls DB Fabric directly:

1. Enter the website's address under **Websites that may call your APIs**, such as `https://shop.example.com`. One on each line.
2. Press **Save websites**.

Programs on a server or a phone need nothing here. A single `*` allows every website. Use that only for endpoints that anyone may read.

Visitors can read an API key that is used in a web page. Give that key access to only the endpoints the page needs, and a limit of [requests per minute](09-api-keys.md).
