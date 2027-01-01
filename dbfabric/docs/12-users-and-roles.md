# Users and roles

Add your colleagues, and decide what each one can do.

Only Admins can open **Users and sign-in**.

## Choose a role

| | Reader | Maintainer | Admin |
| --- | --- | --- | --- |
| See databases, tables, migrations, endpoints and their history | Yes | Yes | Yes |
| See rows of data | No | Yes | Yes |
| Connect databases, run migrations, create endpoints and API keys | No | Yes | Yes |
| Manage users, sign-in, notifications, backups and allowed websites | No | No | Yes |
| See the audit log | No | No | Yes |

Give people the smallest role that lets them do their work. A manager who wants to see whether the nightly copy ran needs Reader. Somebody who builds integrations needs Maintainer. Have at least two Admins, so that one can help the other.

## Add a person

1. Open **Users and sign-in** and press **Add a user**.
2. Enter a user name. In the hosted service, enter an email address, and the person gets an invitation by email.
3. Choose the role and press **Add user**.
4. If you see a temporary password, copy it and pass it on in a safe way. It is shown only once, and has to be changed at the first sign-in.

![Adding a user and choosing a role](img/add-user.png)

To let people sign in with their work account instead, set up [Microsoft Entra ID](13-entra-id.md) or [Active Directory](14-active-directory.md).

## Change or remove a person

- **Role:** choose another one in the list. It applies at once.
- **Reset password** gives a new temporary password and signs the person out everywhere.
- **Turn off** keeps the account but stops the person from signing in.
- **Delete** removes the account. What the person created stays.

When somebody leaves, press **Turn off** the same day. API keys they made keep working, because keys belong to the app. Open the person's profile to see them, and replace the ones the person could have copied.

## Good to know

- The app always keeps at least one Admin who signs in with a password.
- You can't change your own role.
- After too many wrong passwords, sign-in waits 15 minutes.
