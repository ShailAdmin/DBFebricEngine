# Turn on HTTPS
<!-- operator -->

Protect passwords, API keys and data on their way between people and the server.

You need HTTPS before you let other people sign in, and for [Microsoft Entra ID](13-entra-id.md). The steps use nginx and a free certificate from Let's Encrypt.

## Before you start

1. Point a name such as `data.example.com` at the server, with an A record at your domain provider.
2. Open ports 80 and 443 in the firewall or security group.

## Ubuntu and Debian

```bash
sudo apt install nginx certbot python3-certbot-nginx
```

## Amazon Linux 2023 and RHEL 9 style systems

```bash
sudo dnf install nginx && sudo systemctl enable --now nginx
sudo setsebool -P httpd_can_network_connect 1     # only if SELinux is on
sudo /opt/dbfabric/venv/bin/python -m venv /opt/certbot
sudo /opt/certbot/bin/pip install certbot certbot-nginx
```

Use `/opt/certbot/bin/certbot` instead of `certbot` below.

## The app for your own company

```bash
sudo cp deploy/nginx.conf /etc/nginx/conf.d/dbfabric.conf
sudo nano /etc/nginx/conf.d/dbfabric.conf         # change the server name
sudo deploy/install.sh --host 127.0.0.1           # only nginx can reach the app now
sudo certbot --nginx -d data.example.com
```

## The hosted service

```bash
sudo cp deploy/nginx-saas.conf /etc/nginx/conf.d/dbfabric-saas.conf
sudo nano /etc/nginx/conf.d/dbfabric-saas.conf    # change the server name
sudo deploy/install.sh --saas --host 127.0.0.1
sudo certbot --nginx -d app.example.com
```

## Check it

1. Open the `https://` address and sign in.
2. Close ports 8080 and 8090 in the firewall.
3. Change the address of the app under **Notifications** and **Microsoft Entra ID**, or the address of the service under **Service settings**.
4. Tell the developers who use your APIs about the new address.

## Look after it

A certificate lasts 90 days. On Ubuntu and Debian it is renewed by itself. On other systems, run `certbot renew` once a day from cron. Test it with:

```bash
sudo certbot renew --dry-run
```
