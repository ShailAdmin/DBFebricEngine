# Plan and usage

See how much of your plan you use, and change to another one.

This section is only in the hosted service, and only Admins can open it.

## Read the page

Each bar shows what you use and what your plan allows: users, databases, migrations, endpoints, live syncs, runs at the same time, and for each month the API calls, the copied rows and the data sent out. The monthly ones start again from zero on the date shown.

**Data sent out** is what goes to your target databases and what your APIs answer. Trying out an endpoint in the app counts as an API call.

## When you reach a limit

What goes over the limit is refused with a message. Nothing is deleted, and you are never charged extra. You can wait for the next month, use less, or change your plan.

To use less:

- Set large tables to **Only new or changed rows** in the [migration](04-migrations.md).
- Run schedules less often.
- Let applications keep an answer for a while instead of asking again each time.

## Change your plan

1. Press **Ask for** under the plan you want.
2. Write a message if you have a question, and press **Send request**.
3. We contact you to arrange the payment. Your plan changes when it arrives.

Changing to Free applies at once. Live syncs that the Free plan doesn't include are turned off.

## When a plan ends

Admins get an email before the last day. After it, everything keeps working for a few more days. Then migrations, live syncs and APIs stop, but you can still sign in, and nothing is deleted. They work again when you renew.

## Your address

The page also shows the address of your organisation. Everyone signs in there, and your APIs start with the same address, followed by `/api`.
