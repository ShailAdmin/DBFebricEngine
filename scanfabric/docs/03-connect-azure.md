# Connect Microsoft Azure
Let this service read the settings of one subscription, or of all subscriptions in your directory.

Azure is marked **Preview**: compare the first results with the Azure portal.

## Set it up
1. Open **Platforms** and press **Connect** under Microsoft Azure.
2. Choose one subscription or **All subscriptions**. For all of them you need to be Global Administrator. The page then shows one more step, which lets you give access to all subscriptions.
3. Open Cloud Shell with Bash at the top of the Azure portal, and run the command from the page. It creates an app registration with the role **Reader**.
4. Copy three values into the page here: `tenant` is the directory ID, `appId` the application ID, and `password` the client secret.
5. In Microsoft Entra ID, open **App registrations**, then `compliance-and-security`, then **API permissions**. If `Directory.Read.All` and `Policy.Read.All` are not granted yet, press **Grant admin consent**.
6. Press **Test**, tick the subscriptions to scan, save, and press **Scan now**.

## Look after it
- The client secret ends after one year. Create a new one before that, and enter it under **Edit**.
- New subscriptions are included in the next scan when you chose all of them.
- The Reader role is also enough to copy the findings of Microsoft Defender for Cloud.

## When something goes wrong
| Message | What to do |
| --- | --- |
| Needs the Reader role on this subscription | Give the app registration the role. It can take a few minutes to work |
| Needs the Microsoft Graph permissions | Grant admin consent, as in step 5 |
| Microsoft did not accept the sign-in | Enter the **value** of the client secret, not its ID |
