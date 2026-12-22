# تشغيل البوت 24 ساعة من غير اللابتوب

السيرفر بيرد على تليجرام على طول. اللابتوب لما يكون مفتوح بيكمّل لوحده: بيلف على المتاجر اللي بترفض السيرفرات ويبعت الجديد
للسيرفر. ولو السيرفر وقع، اللابتوب بيرجع يرد بعد حوالي 15 دقيقة. مش محتاج تقفل أو تظبط حاجة على اللابتوب.

## قبل أي حاجة: ملف `.env`
خد نسخة من `.env` بتاع اللابتوب وزوّد فيها توكن من GitHub (Settings ← Developer settings ← Fine-grained tokens) للريبو ده بس،
بصلاحية **Contents** و**Variables** و**Pages** (Read and write):

```
SYNC_REPO=owner/repo
SYNC_TOKEN=<التوكن>
GH_REPO=owner/repo
GH_TOKEN=<نفس التوكن>
```
امسح منها أي سطر فيه مسار ويندوز زي `D:\...` (`DB_PATH`، `SYNC_DIR`). الملف ده سر: ماترفعهوش على GitHub.

## سيرفر لينكس (Oracle Always Free أو أي أوبونتو)
```
git clone https://github.com/JohnnGamil/mobile-deals-bot pricebot && cd pricebot
# انقل ملف .env هنا (scp)
bash deploy/install.sh
```
في Oracle اختار **VM.Standard.A1.Flex** (1 OCPU و6 جيجا) أو **VM.Standard.E2.1.Micro**، ونظام Ubuntu.
مش محتاج تفتح أي بورت: البوت هو اللي بيكلم تليجرام.

## موبايل أندرويد قديم على الشاحن
نزّل **Termux** و**Termux:Boot** من F-Droid، وبعدين:
```
pkg install -y git && git clone https://github.com/JohnnGamil/mobile-deals-bot pricebot && cd pricebot
bash deploy/termux.sh && ./run.sh &
```
واقفل توفير البطارية لتطبيق Termux من إعدادات الموبايل.
