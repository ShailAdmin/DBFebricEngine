# Audit log

See who signed in, who changed something and who ran a migration.

Only Admins can open this section. It is always on, and there is nothing to set up.

## Use it

Each line shows when it happened, who did it, what they did, to what, and the address they came from. Type a name, an activity or part of one to search.

Press **Download as CSV** to open the lines in a spreadsheet or keep them. The file holds what your search shows.

## Questions it answers

- **Who deleted this migration?** Search for its name.
- **Did somebody try to get in?** Search for `refused`, and look at the addresses.
- **What did this person change last week?** Search for the user name.

## Look after it

- Look through it once a month. Check new users, new roles and new API keys.
- The app keeps the newest 200,000 lines. If you have to keep them longer, download the file regularly.
- Nobody can change or delete a line in the app. On your own server, somebody with full access to the machine could still change the file it is stored in, so keep downloaded copies elsewhere.
