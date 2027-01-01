# Examples

Four common jobs, from start to finish.

## Copy a live database into a reporting database every night

Reports then no longer slow down the database your customers use.

1. Connect the live database with a user that can only read, and the reporting database with one that can create tables. See [Databases](03-databases.md).
2. Set up a [migration](04-migrations.md) with the tables the reports need.
3. For large tables, choose **Update or add**, and **Only new or changed rows** with the column that holds the time of the last update.
4. Mask names, emails and phone numbers if the reports don't need them. See [Changes to values](05-change-values.md).
5. Press **Run now** and check the result.
6. Press **Set a schedule**: every day at 02:00, with two more tries after a failure.
7. Turn on a [notification](15-notifications.md) for **A migration fails**.

## Move from one database engine to another

For example from SQL Server to PostgreSQL.

1. Connect both databases. Create an empty database as the target.
2. Set up a migration with all tables, and set **Indexes and foreign keys** to **Copy the missing ones**.
3. Set **After each run** to **Compare every value**.
4. Press **Check the plan** and change what it points out.
5. Run it on a copy of the data first, and test your application with the new database.
6. On the day of the move, stop the application, run the migration, read the result of the check, and start the application with the new database.
7. Create defaults, triggers and views in the new database yourself. They are not copied.

If you can't stop for long, set the tables to **Update or add**, turn on [live sync](07-live-sync.md) some days before, and stop the application only until the last changes are across.

## Give a mobile app its data

1. Connect the database with a user that can only read the tables the app needs.
2. Create one [endpoint](08-api-endpoints.md) for the list, such as `/products`, and one for a single record, such as `/products/{id}`.
3. Shape the answer the way the developers of the app want it.
4. Create an [API key](09-api-keys.md) for the app with only these endpoints, and a limit of requests per minute.
5. Send the developers the link to the [API documentation](10-api-documentation.md).

## Take in orders from a partner

1. Connect the orders database with a user that can add rows to one table and nothing else.
2. Create an endpoint with **Add records** and the address `/orders`.
3. Choose the columns the partner fills. Set the status to always be `new`, and the time of arrival to the current time.
4. Create a key for the partner with **Only some** and only this endpoint. Let it end when the contract ends.
5. Ask the partner to send a test order. Look for it under [Activity](11-activity.md), then **API calls**.
