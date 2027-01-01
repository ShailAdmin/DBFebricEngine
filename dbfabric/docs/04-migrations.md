# Migrations

Copy the tables, columns and rows you choose from one database into another.

Maintainers and Admins can set up and run migrations. Everyone can see them and their results.

## Set up a migration

1. Open **Migrations** and press **Set up a migration**.
2. Choose **Copy from** and **Copy into**. Choose a schema on each side if there are several.
3. Tick the tables to copy. The box at the top ticks all of them.
4. Select a table to decide what happens to it. See the next parts.
5. Choose what to do **After each run**, and whether to copy **Indexes and foreign keys**.
6. Press **Check the plan**, then **Save migration**.

![Matching the columns of two tables](img/map-columns.png)

## Choose the table to write to

**Write to table** has the same name as the source table at first. Enter another name if you want one.

- If the table doesn't exist, the first run creates it, with matching column types and its key.
- If it exists, its columns stay as they are.

## Choose what happens to rows that are already there

| Setting | What a run does | Use it for |
| --- | --- | --- |
| **Keep them and add** | Adds rows and changes nothing else | A first copy, or logs that only grow |
| **Update or add** | Updates rows with the same key, adds the others | Repeat runs, schedules and live sync |
| **Replace them all** | Deletes every row in the target table first | Small tables that should match the source exactly |

With **Update or add**, tick the columns under **Match rows by**. The key is ticked for you if the table has one.

## Match the columns

- Untick a column to leave it out.
- For a new table, change a column's name or type on the right.
- For an existing table, drag from the dot on the left to a column on the right, or choose the source in the list next to the column.

## Choose the rows

- **Conditions** limit the rows, such as `country` is `IN`. All conditions have to match.
- **Each run copies** can be set to **Only new or changed rows**. Then choose the column that shows what changed: an ID that only goes up, or a date and time that is set at every update.

With **Only new or changed rows**, the app remembers the highest value it has copied. Rows deleted in the source stay in the target. With **Update or add**, each run goes back five minutes so that nothing is missed, which is why a run without changes can still write a few rows.

To hide or change values on the way, see [Changes to values](05-change-values.md).

## Check the result of each run

**After each run** has three choices:

- **Do not check**
- **Compare row counts** counts both sides. This is quick, and is set for new migrations.
- **Compare every value** looks up every copied row in the target and compares all columns. It takes about as long as another copy.

If other programs write to either database during a run, their changes are reported as differences too.

## Copy indexes and foreign keys

Set **Indexes and foreign keys** to **Copy the missing ones**. They are created after the rows are in. This works between PostgreSQL, CockroachDB, MySQL, MariaDB, SQL Server, Oracle, Db2 and SQLite, and the setting only appears for those.

A foreign key is copied when both tables are in the migration. The run page lists what was left out, and why. Defaults, triggers and views are not copied.

## Run it

1. Open the migration and press **Run now**. If a table is set to **Replace them all**, the app asks first.
2. Watch the progress of each table. **Stop** ends the run after the current batch.
3. Read the result. A failed table shows the reason, with the row and the column if a value didn't fit.

![A finished run, with the rows that were copied for each table](img/migration-run.png)

Each table is saved in one step, so a failed or stopped run leaves that table as it was. DynamoDB, MongoDB, Cassandra, ClickHouse, Elasticsearch, OpenSearch, Redis and BigQuery can't undo a half-finished load: rows written before a failure stay there.

## Change, copy or start over

- **Change mapping** opens the settings again.
- **Duplicate** makes a copy to start from. It has no schedule.
- **Copy everything again** forgets what was copied, so the next run copies every row.
- **Delete** removes the migration and its history. The copied data stays.

To run it again without pressing the button, set [a schedule](06-schedules.md) or turn on [live sync](07-live-sync.md).
