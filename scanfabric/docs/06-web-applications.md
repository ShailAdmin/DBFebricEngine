# Check web applications
See what an attacker sees from outside, for sites of your own.

There are two ways. An application in a connected cloud account needs no proof, because the account shows that it is yours. Any other site has to be proven first.

## An application in your cloud
1. Scan your cloud account.
2. Open **Applications**. It lists load balancers, functions, web apps and servers that can be reached over the web.
3. Press **Check** beside an application. It is checked again each time its cloud account is scanned by schedule.

## Any other site
1. Open **Platforms** and press **Add a site**. Enter the address.
2. Prove that it is yours: add the DNS record of the type TXT that the page shows, or put the small file on the site.
3. Press **Check now**. Nothing is scanned before the proof works.
4. Press **Scan now**.

Leave the record or the file in place, because it is looked for again before every scan.

## What a check does
- It opens up to 25 pages and makes at most 220 requests, one after the other.
- It tries harmless test values in search fields and links. They can show up in your logs and set off an alarm.
- It does not sign in, sends no forms that change something, and guesses no passwords.

Tell your hosting company first if your contract asks for it. Scan only sites that you are allowed to test.
