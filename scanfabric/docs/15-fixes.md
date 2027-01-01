# Run fixes from here
Let an admin close some findings in AWS with one button.

Scans only read. Fixes use a second role, `ScanFabricFix`, which allows only the few changes listed here.

## Turn it on
1. In CloudFormation, open the stack that made the role for scans. In an organisation, that is the stack in the management account.
2. Choose **Update**. If the stack has no setting `AllowFixes`, replace the template with the newest one from the page for connecting AWS.
3. Set `AllowFixes` to **Yes** and submit.
4. Open a finding with the button **Fix it from here**, and press **Turn on for this account**.

Turning it on changes nothing yet. Customers of a hosted service can use it when their provider allows it.

## Run a fix
1. Press **Fix it from here**.
2. Read what is there now, what changes, the exact call to AWS, and how to turn it back.
3. Confirm. The result is kept under **Fixes** and in the audit log, with your name.

## What can be fixed
| Fix | Where |
| --- | --- |
| Encrypt new disks by default | The region |
| Block new public sharing of disk snapshots | The region |
| Block public access | A bucket |
| Renew the key every year | An encryption key |
| Turn on point-in-time recovery | A DynamoDB table |
| Protect from deletion | A DynamoDB table or a load balancer |
| Scan images when they are pushed | An image repository |
| Change the disk from gp2 to gp3 | A disk |

Only fixes that delete nothing and interrupt nothing are offered. Everything else comes with steps to follow. Before you block public access to a bucket, make sure that no website uses it.
