# API keys

Give each application its own key, and decide what it may call.

Maintainers and Admins can create, change and revoke keys.

## Create a key

1. Open **API keys** and press **Create a key**.
2. Enter the name of the application, such as Mobile app.
3. Choose **All endpoints** or **Only some**. Choose only what the application needs.
4. With **All endpoints**, the key can only read. Tick **Also the endpoints that add, update or delete data** if it must change data too. With **Only some**, the key can call every endpoint you tick.
5. Choose how long it works: until it is revoked, for a number of days, or until a date.
6. Enter the **Most requests in a minute**, if you want a limit.
7. Press **Create key** and copy it.

![Creating a key that works for one year and allows 60 requests a minute](img/create-key.png)

The full key is shown only once. The app stores a fingerprint of it, so nobody can look it up later. If it is lost, create a new one.

## Use the key

Send it with every call, in one of these headers:

```text
X-API-Key: YOUR_KEY
Authorization: Bearer YOUR_KEY
```

Keep it in the settings of the application, not in its code. Anyone who can open a web page can read a key inside it, so give such a key access to only the endpoints the page needs. The website's address also has to be [allowed](17-settings.md).

## Change a key without stopping the application

1. Create a new key with the same access.
2. Put it into the application.
3. Wait until **Last used** of the old key stops changing.
4. Press **Revoke** on the old key.

## Look after your keys

- Look at **Last used** now and then, and revoke keys that nobody uses.
- Keys that end within 14 days are marked in the list. Press **Change** to choose a later date.
- If a key may have leaked, revoke it at once. It stops working immediately.
- Keys belong to the app, not to a person. They keep working when the person who made them leaves.

A caller over its limit gets status 429 and a `Retry-After` header that says how many seconds to wait.
