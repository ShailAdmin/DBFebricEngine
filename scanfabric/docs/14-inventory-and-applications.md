# Know what you have
Use the inventory, the list of applications and the diagrams.

The list of applications and the diagrams are still a **preview**, so compare the first results with the console of your cloud.

There is nothing to set up. Every scan of a cloud account updates these pages.

## Inventory
**Inventory** lists every resource with its type, account, tags, creation date, size and last use.

1. Filter by account, type, tags or last use, or search for a name.
2. Choose **Not used for 90 days** to find what nobody needs any more.
3. Press **Excel file of this list** to work with it elsewhere.
4. Open **Flow diagram** beside a resource to see what it is connected with.

Clouds do not say for every resource when it was last used. The page then shows the last activity that the cloud recorded, and says what it was. A change is not the same as use, so ask the owner before you delete something.

## Applications
**Applications** lists what can be reached over the web: load balancers, content delivery, functions, web apps and servers with open web ports. Press **Check** to [look at one from outside](06-web-applications.md), and **Diagrams** to see how it is built.

## Diagrams
- The **flow diagram** shows where requests and data go.
- The **resource map** shows everything a resource is connected with. Press a box to see its own map.
- A dashed line means only that a security group lets one reach the other.
- **Save the picture** downloads it for your own documents.

Everything comes from settings. What an application calls in its own code does not show.
