# Overview

See on one page where your data comes from, what is done with it, and where it goes.

## Read the page

- **The two charts** show the migration runs and the API calls of the last 14 days. Point at a day to see its numbers. Failures have their own colour.
- **Databases** on the left are the ones you connected.
- **Migrations and API endpoints** are in the middle. A line from a database shows that it is read from.
- **Copied into** on the right lists the databases that migrations write to.

Point at a box to see only its lines. Select it to open it.

## Use it every day

1. Look for red. **Not reachable** on a database means that the last check could not open it. A failed migration or endpoint shows it on its box.
2. Select the red box to see the message.
3. Compare the charts with last week. A sudden drop in API calls can mean that an application stopped working, and a sudden rise that one is calling too often.

There is nothing to configure here. The page fills itself from the other sections.

## If the page is empty

Press **Connect a database**. The boxes appear as you add databases, migrations and endpoints. Readers see a message instead of the button, because they can't connect databases.
