# Keep mandatory tags complete
Find resources without the tags your company needs, and add them in bulk with Excel.

## Choose the mandatory tags
1. As an admin, open **Inventory** and press **Change the list** under **Mandatory tags**.
2. Enter each tag, such as `Owner`, `Environment` or `Cost_Center`, and the allowed values if there are only some.
3. Save. The page shows how many resources miss each one.

AWS treats capital letters as different, so write each name exactly. Google Cloud only allows small letters, so names and values are converted there.

## Allow adding tags
It is off for each account until an admin turns it on. Customers of a hosted service can use it when their provider allows it.

| Cloud | What is needed once |
| --- | --- |
| Amazon Web Services | Update the stack and set `AllowFixes` to **Yes** |
| Microsoft Azure | The role **Tag Contributor** for the app registration |
| Google Cloud | A small role of its own. The page shows the commands |

## Add the missing tags
1. Press **Download Excel file**. It has a row for each resource that misses a tag.
2. Fill in the yellow cells and save the file.
3. Press **Upload Excel file**. You see what would change before anything does.
4. Confirm. The result is under **Uploaded files**, with every change.

A tag that is there already is never changed.
