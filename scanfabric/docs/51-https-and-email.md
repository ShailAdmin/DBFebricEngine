# Turn on HTTPS and email
<!-- operator -->
Make the service ready for people outside your network.

## HTTPS
1. Point a name such as `scan.example.com` at the server.
2. Open ports 80 and 443 in the firewall.
3. Install nginx and certbot, then run this in the folder of the project. Change the name in the copied file first.

```
sudo apt install nginx certbot python3-certbot-nginx
sudo cp deploy/nginx-scanfabric.conf /etc/nginx/conf.d/scanfabric.conf
sudo nano /etc/nginx/conf.d/scanfabric.conf
sudo deploy/install-scanfabric.sh --host 127.0.0.1
sudo certbot --nginx -d scan.example.com
```

4. Open **Service settings** and enter the new address under **Address of this service**. It is used in emails and in the script for servers.
5. Close port 8100 in the firewall.

## Email
Open sign-up needs email, to confirm addresses.

1. Open **Service settings** and enter the mail server, port, user name and password.
2. Press **Save and send a test**. The message goes to your own address.
