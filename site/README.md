# Company website

The public website of Info Solution Pvt Ltd, which sells DB Fabric and Compliance and Security. It is plain HTML, CSS and JavaScript, built by a short Python script with no packages to install.

## Change the details

Everything that is only a test value now is in `settings.json`: domain, the app's address, contact details, company number (CIN), plans and prices. The second product has its own address and plans under `scanner`. While `"test"` is `true`, every page says that it is a test version and search engines are told to stay away.

To go live:

1. Replace the test values. `inr` and `usd` hold the price of a month and of a year.
2. Set `"test"` to `false`. The build stops if a test value is left.
3. Have the privacy policy, terms and refund rules in `src/` checked by a lawyer. They are drafts.
4. Point the domain, and one address in front of it for each app (`app.` and `security.`), at the server.
5. Enter the website's address in the app's operator settings, or its contact form is refused. Keep the plans in both apps the same as here.

The footer shows the company's name, registered office, CIN, phone, email and a contact person on every page. Rule 26 of the Companies (Incorporation) Rules, 2014 asks for these on the home page.

## Documentation

The Documentation section is made from the files that the apps show too, in `dbfabric/docs` and `scanfabric/docs`. Change the text there, not here. `docs.py` explains the format. Topics for whoever runs the service, marked with `<!-- operator -->`, stay off the website, and so does any topic that names CIS. Without these files, the section and its link are left out.

## Put it on the server

```bash
git pull && sudo deploy/install-site.sh
```

The script looks for both apps on the same server. In the test version, "Sign in" opens each app on its own port. "Create an account" opens an app's sign-up page only if that app takes sign-ups, and otherwise says that sign-up is not open yet. Run the script again after you install an app or change its port or sign-up setting.

`src/index.html` shows both products side by side, with the company and the contact form. `src/db-fabric.html` describes DB Fabric and `src/cloud-security.html` describes Compliance and Security. The scans of AWS, Azure and Google Cloud are marked as a preview there, because they have not run against a real account. Take the mark off here when you take it off in the app. Do not use the name of the CIS Benchmarks on the site without a CIS membership that allows it.

The test version answers on port 8008. The real one answers on port 80 for your domain, and the script prints the command for HTTPS. It does not touch the apps.

## See it on your own computer

```bash
python3 site/build.py && python3 -m http.server 8000 --directory site/dist
```
