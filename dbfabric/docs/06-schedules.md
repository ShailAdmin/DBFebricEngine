# Schedules

Run a migration by itself, at set times or every so often.

Maintainers and Admins can set schedules.

## Get the migration ready

Look at how each table treats rows that are already in the target:

- **Update or add** suits most schedules.
- **Keep them and add** copies all rows again at every run, so choose **Only new or changed rows** as well.
- **Replace them all** deletes and replaces the rows at every run, without asking.

Run it once by hand, and check the result, before you schedule it.

## Set a schedule

1. Open the migration and press **Set a schedule**.
2. Tick **Run this migration by itself**.
3. Choose **At set times** and pick the days and times, or **Every so often** and pick from every 5 minutes to every 12 hours.
4. Check the **Time zone**. It starts with the one of your computer.
5. Choose what happens **After a failure**: how many more tries, and how long to wait before each.
6. Press **Save schedule**.

![The schedule of a migration that runs every night](img/schedule.png)

The list of migrations shows the next run of each one.

## What happens when something goes wrong

- **A run fails:** only the tables that failed are tried again. Rows are never added twice. If the target can't undo a half-finished load, the run says so and waits for you.
- **A run takes too long:** if it is still going when the next one is due, the next one is skipped.
- **The app was off:** a missed run starts once when the app is back.

[Turn on notifications](15-notifications.md) for **A migration fails**, so that somebody hears about it.

## Change it or turn it off

Press **Change schedule**. Untick **Run this migration by itself** to turn it off. The other settings are kept.
