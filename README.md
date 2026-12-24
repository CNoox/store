# پروژه Shop (قسمت بک اند)
---
**وارد پوشه ای شو که این مسیر ها را دارد:**

```
docker-compose.yml
\backend
\backup
\nginx
README.md
```

**ابتدا Docker رو نصب کن. بعد نصب Docker باید در همین پوشه cmd رو باز کنی، حالا این دستور رو بنویس:**

```
docker compose up --build
```
## مراحل لازم برای ساخت دیتابیس جدید :

**۱. حذف دیتابیس قبلی:**

```
docker exec -it shop_restore_test psql -U shop_user -d postgres -c "DROP DATABASE shop_db WITH (FORCE);"
```

**۲. ساخت مجدد دیتابیس:**

```
docker exec -it shop_restore_test psql -U shop_user -d postgres -c "CREATE DATABASE shop_db OWNER shop_user;"
```

حالا دستور Restore:

```
docker exec -i shop_restore_test pg_restore -U shop_user -d shop_db --no-owner --no-acl --exit-on-error < backup\shop_db.dump
```
%%اگه داکر رو درست نصب کرده باشی هیچ مشکلی رو نباید ببینی.%%

> [!بعد تموم این بدبختیا!]
> **در نهایت توی این آدرس میتونی پروژه بک اند رو ببینی:**
> **[localhost:80/api/schema/swagger-ui/](http://localhost:80/api/schema/swagger-ui/)**

## ==🔴   **یک نکته هم بگم!**   ==

> برای نصب داکر باید از سایت اصلی خودش اقدام کنی. یک حساب کاربری بسازی و نسخه دسکتاپ رو دانلود کنی. اگه نیاز داشت wsl نصب کنی. همچنین برای کار با داکر در اولین بار نیازمند **VPN** هستی.