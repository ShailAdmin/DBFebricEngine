# See what your clouds' security services found
Read the findings of GuardDuty, Security Hub, Defender for Cloud and similar services in one place.

![Cloud alerts with the state of each service](img/cloud-alerts.png)

This section is still a **preview**: compare the first results with the console of your cloud.

## Which services are read
| Cloud | Services |
| --- | --- |
| Amazon Web Services | GuardDuty, Inspector, Macie, IAM Access Analyzer and Security Hub |
| Microsoft Azure | The alerts and the recommendations of Defender for Cloud |
| Google Cloud | Security Command Center |

## Set it up
1. Open **Security setup** and turn on the services that are off. [Some cost money](10-security-setup.md).
2. Wait until the service has looked around. That can take from some minutes to a day.
3. Scan the platform again. Each scan copies what is open.

In AWS, update the stack once with the newest template, so that the findings of Macie can be read. In Google Cloud, [add the role for findings](04-connect-google-cloud.md).

## Use it
1. Look at the table at the top. It says where each service is on, off or could not be asked.
2. Press a service to see only its findings, or choose a severity.
3. Open a line. You see what to do, where it was found, and a link to the steps of the provider.
4. Close the finding in your cloud: fix it, or archive it there. It disappears here with the next scan.

## Good to know
- Security Hub also collects the findings of the other AWS services. They are shown only once.
- For each service, the 500 most serious findings of each region are kept.
- These findings do not change your score, because each provider counts in its own way.
- This is a copy from the last scan, not a live alarm. Let the clouds send urgent alerts to your team directly.
