# Connect Amazon Web Services
Let this service read the settings of one AWS account, or of every account in your organisation.

AWS is marked **Preview**: compare the first results with the AWS console.

## Which way to choose
| Access | When |
| --- | --- |
| Role | The best choice. Nothing secret leaves your account |
| Access key | When a role is not possible |

## One account
1. Open **Platforms** and press **Connect** under Amazon Web Services.
2. Choose **One account** and **Role**.
3. Download the CloudFormation template from the page. Your own external ID is already in it.
4. In the AWS console, open CloudFormation, choose **Create stack**, upload the file and create it. Tick the box about IAM resources.
5. Come back, enter the account ID with 12 digits, and press **Test**.
6. Save, then press **Scan now**.

## The whole organisation
You need to be an administrator of the management account.

1. Choose **The whole organisation** and enter the ID of the management account.
2. In the management account, open CloudFormation, then StackSets. If you see **Activate trusted access**, press it.
3. Download `scan-organisation.yaml` from the page. This one file covers the management account and all member accounts.
4. Create a stack from it with the name `compliance-and-security`. If the management account already has a stack that made the role `ScanFabricReadOnly`, update that stack with the new file instead.
5. If `OrganizationRoot` is empty, copy the ID that starts with `r-` from AWS Organizations.
6. When the stack is complete, open StackSets, then `ScanFabricReadOnly`, then **Stack instances**. Every member account should say CURRENT.
7. Press **Test** here. You see every account. Tick the ones to scan, save, and press **Scan now**.

Accounts that join the organisation later get the role by themselves.

## What the role may do
It has AWS's own policy `SecurityAudit` and a few more read permissions. It cannot read your files, database contents or secrets.

The template also has a setting `AllowFixes`. Leave it at **No**, unless you want to [run fixes](15-fixes.md) or [add tags](13-tags.md) from here.

## Update the role
A new version of this service sometimes needs more read permissions. A page then says which one is missing. Download the template again and update your stack with it: **Update**, then **Replace existing template**.

## When something goes wrong
| Message | What to do |
| --- | --- |
| The role already exists | Update the stack that made it. If no stack made it, delete the role in IAM and create the stack again |
| You must enable organizations access | Activate trusted access under StackSets |
| ROLLBACK_COMPLETE | Look at the first line with FAILED under **Events**. Delete the stack before you try again |
| An account says OUTDATED | Read its status reason. Often the role exists there, or a policy of the organisation forbids new roles |
| The role is missing in this account | The stack did not reach it. Look at **Stack instances** |
