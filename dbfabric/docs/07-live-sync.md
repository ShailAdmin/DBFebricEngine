# Live sync

Keep the target within seconds of the source, until you turn it off.

Maintainers and Admins can turn it on. In the hosted service, your plan sets how many live syncs you can have.

## Live sync or a schedule?

Use a [schedule](06-schedules.md) if the data may be minutes or hours old. Use live sync when people or programs need it now, such as stock levels in a web shop. Live sync reads the source all the time, so it puts more work on it.

## Get the migration ready

1. Set every table to **Update or add**.
2. For large tables, set **Each run copies** to **Only new or changed rows**, with a column that is set at every update, such as `updated_at`.
3. Create an index on that column in the source. Without one, the source has to search the whole table every few seconds.
4. Turn off the schedule of the migration, if it has one.

A table without such a column is read whole every time. That works for up to 500,000 rows.

## Turn it on

1. Open the migration and press **Turn on live sync**.
2. Choose how often to look for changes. Five seconds is a good start.
3. Decide whether to delete rows from the target when they are gone from the source. Read the next part first.
4. Press **Turn on live sync**.

![A live sync that is running](img/live-sync.png)

The first round copies everything. After that the page shows **Live**, when the source was last checked, and how many rows were written.

## Deleted rows

Deleting is off at first, and rows that are deleted in the source then stay in the target.

When you turn it on, the app compares the keys of all rows every few minutes and deletes each target row that is not in the source. **That includes rows that another program put there**, so use it only for tables that nothing else writes to. If the source table is empty, or more than half of the target would go, nothing is deleted and the page says so.

## Look after it

- **If it says that there is a problem**, read the message. The app keeps trying and catches up by itself. An email goes out after three failed rounds in a row, to people who asked to hear about failed migrations.
- **Before you change the mapping**, turn live sync off. Turn it on again afterwards.
- **After a restart** of the app it goes on by itself.

## Good to know

Live sync asks the source for changes. It doesn't read the database's own change log. A row that changes twice between two rounds is copied once, and a change that doesn't touch the last-updated column is not seen.

In the hosted service, tables that are read whole are compared up to 500,000 rows in all for each organisation, and take turns with other large syncs.
