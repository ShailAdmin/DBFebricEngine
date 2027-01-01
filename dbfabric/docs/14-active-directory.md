# Sign in with Active Directory

Let people sign in with their Windows user name and password.

Use this for an Active Directory server on your own network. For Microsoft 365 accounts, use [Microsoft Entra ID](13-entra-id.md). You need to be an Admin.

DB Fabric has to reach a domain controller on port 636 (LDAPS) or 389 (StartTLS). The connection is always encrypted. The hosted service can't reach private networks, so there it only works if your domain controller can be reached from the internet, which we don't recommend. Use Entra ID there.

## Prepare your directory

1. Create an ordinary account for the app, which it uses to look people up. It needs no extra rights. Give it a password that doesn't end, or note when it does.
2. Create or choose three groups, for example `DBFabric Admins`, `DBFabric Maintainers` and `DBFabric Readers`, and add people to them.

## Set it up

1. Open **Users and sign-in**, then **Active Directory**.
2. Enter the **Domain controller**, such as `dc1.corp.example.com`. Separate several with commas. The next one is used when one doesn't answer.
3. Choose the **Encryption**. The port follows from it.
4. Under **Certificate of the server**, choose **Check with a certificate I paste** if your company has its own certificate authority, and paste the authority's certificate. The name you entered has to be in the server's certificate.
5. Enter the account that reads the directory, and its password.
6. Under **Who gets which role**, enter the names of the groups.
7. Under **Test the settings**, enter somebody's user name and press **Test**. You see the role the person would get.
8. Tick **Let people sign in with their Windows user name and password** and press **Save settings**.

People then sign in on the usual page, with a name such as `asha`, `CORP\asha` or `asha@corp.example.com`.

## Good to know

- Groups inside groups count. The primary group of an account, usually Domain Users, does not. Use **Everyone else in your directory** for that.
- Somebody in several groups gets the highest role.
- The role is read at each sign-in, and people have to sign in again after 12 hours. To keep somebody out at once, also press **Turn off** in the list of users.
- Accounts with a password in DB Fabric keep working when the directory doesn't answer.
- **Do not check** under the certificate is only for trying things out. Someone on your network could collect passwords.
