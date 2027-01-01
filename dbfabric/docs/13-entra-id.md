# Sign in with Microsoft Entra ID

Let people sign in with their Microsoft work account, and give them a role through your directory.

Microsoft Entra ID used to be called Azure AD. You need to be an Admin in DB Fabric, and be allowed to register applications in Entra ID. In the hosted service, your plan has to include single sign-on. On your own server, turn on HTTPS first, because Microsoft only returns people to HTTPS addresses.

## In the Microsoft Entra admin center

1. Open **App registrations** and create an app for accounts in your directory only.
2. Add a redirect URI of type **Web**. Copy it from DB Fabric: open **Users and sign-in**, then **Microsoft Entra ID**. It is shown on the right.
3. On the app's **Overview** page, copy the tenant ID and the client ID.
4. Under **Certificates & secrets**, create a client secret and copy its value. Note the day it ends.
5. Under **App roles**, create three roles for users and groups with the values `Admin`, `Maintainer` and `Reader`.
6. Under **Enterprise apps**, open the app, go to **Users and groups**, and assign people or groups to a role.

## In DB Fabric

1. Open **Users and sign-in**, then **Microsoft Entra ID**.
2. Enter the tenant ID, the client ID and the secret. On your own server, also enter the address of the app.
3. Under **Who gets which role**, enter the value of the app role for each role, such as `Admin`.
4. Choose what happens with **Everyone else in your directory**. Keep **Cannot sign in** unless everyone may look.
5. Tick **Let people sign in with their Microsoft work account** and press **Save settings**.
6. Open the sign-in page in a private window and press **Sign in with Microsoft** to try it.

## Use security groups instead of app roles

Enter the object ID of each group instead of the role's value. In Entra ID, open **Token configuration** and add the groups claim to the ID token.

## Look after it

- **Before the client secret ends**, create a new one and enter it here. If it ends, nobody can sign in with Microsoft until you do. Put the date in your calendar.
- People get their role from Entra ID at each sign-in, and have to sign in again after 12 hours.
- To keep somebody out at once, also press **Turn off** for the person in the list of users.
- Sign-in with a password keeps working for accounts that have one, so an Admin can still get in if something is wrong with these settings.

## If it doesn't work

| What you see | What to check |
| --- | --- |
| Microsoft says that the redirect URI does not match | The address in Entra ID must be exactly the one shown in DB Fabric, with `https://` |
| You are signed in to Microsoft, but refused here | The person has no role. Assign one under **Enterprise apps** |
| Nobody can sign in any more | The client secret may have ended |
