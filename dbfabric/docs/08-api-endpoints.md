# API endpoints

Define an address that other applications call to read, add, update or delete data.

Maintainers and Admins can create endpoints. Everyone can see them.

## Create an endpoint that reads

1. Open **API endpoints** and press **Create an endpoint**.
2. Under **What it does**, keep **Read records**.
3. Under **Address**, enter a path such as `/customers` or `/customers/{id}`. A part in braces is a value that the caller fills in.
4. Choose **Who can call it**. Keep **Only with an API key** unless the data may be seen by anyone.
5. Write a **Description**. Developers see it in the [API documentation](10-api-documentation.md).
6. Under **Data**, choose the database and the table.
7. Tick the **Fields in the response**. Rename one by typing in the box next to it. Use dots to group fields: `address.city` goes inside `address`.
8. Under **Which records**, add a condition for each value from the request, such as `id` equals **from the request** `id`.
9. Under **Response payload**, choose **A list of records** or **One record**, and shape the answer. See the next part.
10. Press **Send request** under **Try it**, then **Create endpoint**.

![An endpoint that returns one customer, with the answer on the right](img/api-endpoint.png)

## Shape the answer

Write any JSON. Put these words where the values should go:

| Word | Becomes |
| --- | --- |
| `"{{data}}"` | The records, or the one record |
| `"{{count}}"` | The number of records in this answer |
| `"{{total}}"` | The number of all matching records |
| `"{{has_more}}"` | `true` if there are more records |
| `"{{limit}}"` and `"{{offset}}"` | The page size, and how many records were skipped |
| `"{{now}}"` | The current time |
| `"{{params.name}}"` | The value the caller sent for `name` |

For example:

```json
{
  "status": "success",
  "count": "{{count}}",
  "customers": "{{data}}"
}
```

Leave the box empty to return the data alone.

## Return long lists in pages

Set **Records per call** and **Most a caller can ask for**. Callers ask for the next page with `?limit=100&offset=100`. Choose a column under **Sort by**, so that the pages don't overlap.

## Use a SQL query

For joins and totals, choose **Write a SQL query** instead of a table. Write one SELECT statement, and use `:name` for a value from the request:

```sql
SELECT c.name, SUM(o.total) AS spent
FROM customers c JOIN orders o ON o.customer_id = c.id
WHERE c.city = :city
GROUP BY c.name
```

Press **Read the columns** to rename them. The values are passed to the database separately from the query, so a caller can't change it. Use a database user that can only read as well. This choice is not there for databases without SQL.

## Describe the values callers send

**Values from the request** lists every value you used. For each one, set the type, whether it is required, and what happens if it is not sent. If a value for a condition is optional and not sent, that condition is skipped.

## Create an endpoint that changes data

Choose **Add records**, **Update records** or **Delete records** under **What it does**.

- **Add:** choose the columns to fill, and where each value comes from: the request, a fixed value or the current time. To accept a list of records in one call, raise **Most records in one call**.
- **Update:** say which record, usually by its key, and which columns can change. A value that is not sent stays as it is.
- **Delete:** say which record.

These endpoints always need an API key, and the key must be [allowed to change data](09-api-keys.md). If a call matches more records than you allow, nothing is changed and the caller gets status 409. **Try it** really changes the data, so it asks you first.

## Call it

```bash
curl https://YOUR-ADDRESS/api/customers/42 -H 'X-API-Key: YOUR_KEY'
```

The page shows this command for your endpoint under **Call it from anywhere**, ready to copy. You can also send the key as `Authorization: Bearer YOUR_KEY`.

| Status | Means |
| --- | --- |
| 200 or 201 | It worked |
| 400 | A value is missing or has the wrong form |
| 401 | The API key is missing, wrong or expired |
| 403 | The key may not call this endpoint |
| 404 | No record matches, or there is no such endpoint |
| 409 | The record exists already, or too many records match |
| 405 | The address exists, but not with this method |
| 429 | The key made too many requests. Wait as long as `Retry-After` says. In the hosted service, also when the monthly limit of the plan is reached |
| 502 | The database did not answer, or took too long |

## Look after it

- The page of an endpoint lists its last calls, with the status and the time each took. [Activity](11-activity.md) shows the calls to all endpoints.
- **Answer calls to this endpoint** turns it off without deleting it.
- **Duplicate** makes a copy that is turned off.
- Before you rename a field or delete an endpoint, ask who uses it. Callers notice at once. To change an answer, make a copy with a new path, such as `/v2/customers`, and delete the old one when nobody calls it any more.
- If an endpoint is slow, create an index in the database on the columns it searches. Queries stop after 30 seconds.
