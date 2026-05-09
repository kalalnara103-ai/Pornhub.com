# Just Frame Bot 2.0

بوت ديسكورد متكامل لإدارة السيرفر.

---

## التثبيت

### المتطلبات
- Python 3.11+
- Discord Bot Token

### تشغيل محلي

1. نسخ الملفات
2. إنشاء ملف `.env`:
```
DISCORD_BOT_TOKEN=your_token_here
BOT_OWNER_ID=your_discord_id
```
3. تثبيت المكتبات:
```bash
pip install -r requirements.txt
```
4. تشغيل البوت:
```bash
python main.py
```

---

## الاستضافة على Railway

1. ارفع الملفات على GitHub
2. اربط الريبو بـ [Railway](https://railway.app)
3. أضف متغيرات البيئة في Railway:
   - `DISCORD_BOT_TOKEN`
   - `BOT_OWNER_ID`
4. Railway سيشغل البوت تلقائياً

---

## الأوامر

### ✏️ نو رولز
| الأمر | الوصف | الصلاحية |
|-------|--------|-----------|
| `kaddnoroles @user` | إعطاء نو رولز (مع اختيار مدة وسبب) | Mod+ |
| `kremovenoroles @user` | رفع نو رولز (يعطيه رول just) | Mod+ |
| `kclearnoroles` | رفع نو رولز من الكل | Owner |
| `kcheck @user` | شيك على حالة شخص | Mod+ |
| `recover` | عرض المأخذين نو رولز | Mod+ |
| `krecover` | استعادة الرولات الأصلية للكل | Mod+ |

### ⛔ البلاك ليست
| الأمر | الوصف | الصلاحية |
|-------|--------|-----------|
| `kblacklist @user` | بلاك ليست + باند | Owner |
| `kremoveblacklist @user` | رفع البلاك ليست + أنباند | Owner |
| `kblacklistlist` | عرض قائمة البلاك ليست | Owner |

### 👑 إدارة البوت
| الأمر | الوصف | الصلاحية |
|-------|--------|-----------|
| `kaddowner @user` | إضافة أونر | Owner |
| `kremoveowner @user` | حذف أونر | Owner |
| `kaddadmin @user` | إضافة ادمن | Owner |
| `kremoveadmin @user` | حذف ادمن | Owner |
| `kaddmod @user` | إضافة مود | Admin+ |
| `kremovemod @user` | حذف مود | Admin+ |
| `kownerlist` | قائمة الأونرات | Owner |
| `kadminlist` | قائمة الادمنز | Owner |
| `kmodlist` | قائمة المودز | Admin+ |

### 📢 اللوقات (Owner فقط)
| الأمر | الوصف |
|-------|--------|
| `#logbl #channel` | تحديد لوق البلاك ليست |
| `#logno #channel` | تحديد لوق النو رولز |
| `#logre #channel` | تحديد لوق الريكفر |

### 📋 مساعدة
| الأمر | الوصف |
|-------|--------|
| `khelp` | عرض جميع الأوامر |

---

## ملاحظات مهمة

- صاحب السيرفر يكون دائماً أونر بالبوت تلقائياً
- الشخص المبلاك ليست يتباند تلقائياً ولا يُرفع عنه إلا بـ `kremoveblacklist`
- رول `No Roles` يُعاد تلقائياً إذا حاول أحد شيله
- `kremovenoroles` يعطي رول `just` وليس الرولات الأصلية
- `krecover` يرجع الرولات الأصلية
