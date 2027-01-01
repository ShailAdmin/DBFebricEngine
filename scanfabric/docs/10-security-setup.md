# Close the gaps in your security setup
Find the protection that your clouds offer and that is not turned on, and turn it on.

![Security setup with the gaps in each account](img/security-setup.png)

## Use it
1. Open **Security setup**. The table shows for each account how many protections are on, by topic.
2. Press an account to see only its gaps.
3. Under **What to turn on**, start at the top of each group. Choose **Free only** to begin with what costs nothing.
4. Open a line. It says why it matters, where it is missing, how to turn it on, often with a command, and what makes it cost money.
5. Turn it on in your cloud, then scan again. The line moves from **To do** to **All**.

This service does not turn anything on by itself.

## What the states mean
| State | What it means |
| --- | --- |
| On | It is on everywhere |
| Partly on | It is missing in some regions, accounts or resources |
| Off | It is missing everywhere |
| Accepted | Somebody in your team decided that it is fine without it |
| Could not look | The reason is written beside it |
| Look yourself | The provider does not say reliably whether it is on. Follow the steps to look |
| Organisation not scanned | It is a setting of the whole organisation. Connect the organisation to see it |

Protection for something that an account does not have, such as a firewall for websites without a website, is not listed.

## What it costs
- **Free** costs nothing.
- **Storage only** means that you pay for the place where logs are kept.
- **Costs money** is charged by use. Open the link to the prices first, and try it in one account.

## What the scans do not see
This part lists accounts that could not be reached, regions that are left out, old scans and missing permissions. A gap there would show on no other page, so empty this list too.

## A good order to start
1. A second factor for the root user and for everybody.
2. One record of all activity, for all accounts: CloudTrail, the activity log or audit logs.
3. Blocking public access to storage.
4. Backups of servers and databases.
5. A service that watches for attacks, such as GuardDuty or Defender for Cloud.
