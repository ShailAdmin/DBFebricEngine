# Connect Google Cloud
Let this service read the settings of one project, or of all projects in your organisation.

Google Cloud is marked **Preview**: compare the first results with the Google Cloud console.

## Set it up
1. Open **Platforms** and press **Connect** under Google Cloud.
2. Choose one project or the whole organisation. For the whole organisation you need to be Organization Administrator, and enter the ID of the organisation.
3. Open Cloud Shell in the project where the service account can live, and run the commands from the page. They turn on the interfaces that are needed, and create a service account that can only read, with a key.
4. Paste the whole content of the key file here, from the first to the last brace, and press **Test**.
5. Delete the key file in Cloud Shell, tick the projects to scan, save, and press **Scan now**.

If Google refuses to create the key, your organisation does not allow key files. The page has the commands for an exception that covers only this project.

## Roles
| Role | What it is for |
| --- | --- |
| Viewer and Security Reviewer | The settings of the projects |
| Security Center Findings Viewer | The findings of Security Command Center |
| Organization Viewer | The settings of the organisation itself |

## If you connected it before Cloud alerts existed
Add the new role, and turn on two interfaces in the project of the service account. For one project, run this in Cloud Shell:

```
PROJECT=your-project-id
SCAN=security-scan@$PROJECT.iam.gserviceaccount.com
gcloud services enable securitycenter.googleapis.com serviceusage.googleapis.com --project=$PROJECT
gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$SCAN --role=roles/securitycenter.findingsViewer --condition=None
```

For a whole organisation, use this as the last line, with the ID of your organisation:

```
gcloud organizations add-iam-policy-binding ORGANISATION_ID --member=serviceAccount:$SCAN --role=roles/securitycenter.findingsViewer --condition=None
```
