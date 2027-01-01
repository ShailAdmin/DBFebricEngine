# Customers, plans and payments
<!-- operator -->

Add customers, record what they pay, and answer their requests.

These sections are on the operator pages of the hosted service, at `/operator`.

## Customers

The list shows every organisation with its plan, its state and how much it uses.

**To add one yourself:**

1. Press **Add a customer**.
2. Enter the organisation, its first admin and that person's email address, and choose a plan. Enter a date under **Until** if the plan has an end.
3. Press **Add customer**. The admin gets an email. If email isn't set up, pass on the link that you see. It works once, for 7 days.

**On a customer's page** you can:

- **Approve** a new sign-up, if you chose to approve each one.
- **Record a payment**, see the next part.
- **Agree on other limits** for this customer only.
- **Edit** the contact, the plan, the end date and your notes.
- **Pause** everything at once, for example when somebody misuses the service. Nothing is deleted, and **Turn on** brings it back.
- Make a **New invitation link** if the first one was lost.
- **Delete** the customer for good. The name has to be typed to confirm, and it can't be undone.

## Payments

The app doesn't take payments itself.

1. Send the customer an invoice and wait for the money.
2. Open the customer and press **Record a payment**.
3. Choose the plan and the period, and check the amount and the day it is paid until.
4. Enter the number of the invoice or the transfer, and press **Record payment**.

The plan is extended, and the customer sees the payment under [Plan and usage](19-plan-and-usage.md). Customers get an email before their plan ends. After the last day there are more days of grace, 7 at first. Then migrations and APIs stop until you record a payment.

## Requests

New sign-ups, wishes for another plan and messages from your website arrive here, and as an email to your support address. The number in the menu counts the open ones. Press **Mark as done** when you have answered.

## Plans

**Edit** changes the price, the limits and the free trial of a plan. Leave a limit empty for no limit, and the price empty for **on request**. A change applies at once to every customer on the plan, so for a new price add a new plan instead. Untick **Offer it to customers** to stop selling a plan without moving the customers who have it.

Keep the prices on your website the same. They are set separately.

**Data sent out** is there because cloud providers charge for it. The number is an estimate, so compare it with your bill.

## Audit log

It lists what operators did and who signed up. Each organisation has its own log that only its admins see.

## Every week

1. Answer what is open under **Requests**.
2. Look for customers whose plan ends soon, and send the invoice.
3. Look for customers who are close to a limit. They may need a larger plan.
