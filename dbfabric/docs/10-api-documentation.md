# API documentation

Give developers a page that describes your endpoints, always up to date.

This section describes **your** APIs. The pages you are reading now describe DB Fabric itself.

## Share it with developers

1. Open **API documentation** and press **Copy link for developers**.
2. Send them the link, and their [API key](09-api-keys.md) in a safer way, such as a password manager.
3. They open the link, enter the key and press **Show my endpoints**. They need no account.

They see the public endpoints and the ones their key can call. The key is not stored.

## Use it

For each endpoint, the page shows the values to send, the fields that come back, an example, and the status codes for errors. **Try it** sends a real request. An endpoint that changes data really changes it.

**Download openapi.json** saves the same description in the OpenAPI 3.1 format. Tools such as Postman can import it, and others can make program code from it. It is also at `/docs/openapi.json`.

## Make it useful

There is nothing to turn on. The page is built from your endpoints, so what you write there shows up here:

- the **Name** and **Description** of the endpoint
- the **Description** of each value under **Values from the request**

Endpoints that are turned off are left out.
