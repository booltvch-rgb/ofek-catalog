# קטלוג היוטיוב של אופק

משימה יומית ב-GitHub Actions שמגלה סדרות ופודקאסטים חדשים ביוטיוב ומעדכנת פרקים.
התוצאה נשמרת בקובץ `catalog/yt.json`. אופק מושך את הקובץ פעם ביום, בלי שום מפתח במכשיר.

## הקמה חד-פעמית (כ-10 דקות)

### 1. מאגר ב-GitHub
1. ב-github.com לוחצים על **New repository**, ובשם כותבים `ofek-catalog`. המאגר צריך להיות **Public**, כי אופק קורא את הקובץ בלי התחברות.
2. בדף המאגר לוחצים על **Add file ← Upload files**, וגוררים את כל התוכן של התיקייה הזו (כולל התיקייה `.github`). אחר כך לוחצים על **Commit changes**.
   התיקייה `.github` מוסתרת במחשב. אם היא לא עלתה, יוצרים קובץ חדש בשם `.github/workflows/yt-catalog.yml` ומדביקים בו את התוכן שלו.

### 2. מפתח YouTube Data API (חינם)
1. נכנסים ל-console.cloud.google.com ויוצרים פרויקט חדש, למשל `ofek`.
2. ב-**APIs & Services ← Library** מחפשים **YouTube Data API v3** ולוחצים על **Enable**.
3. ב-**APIs & Services ← Credentials** לוחצים על **Create credentials ← API key**, ומעתיקים את המפתח.
4. לא חובה, אבל מומלץ: ב-**Edit API key ← API restrictions** בוחרים רק YouTube Data API v3.

### 3. חיבור המפתח למאגר
במאגר נכנסים ל-**Settings ← Secrets and variables ← Actions ← New repository secret**:
- Name: `YT_API_KEY`
- Secret: המפתח שהעתקתם

### 4. הרצה ראשונה
בלשונית **Actions** בוחרים **Ofek YouTube catalog**, ולוחצים על **Run workflow**.
אחרי כ-2 דקות הקובץ `catalog/yt.json` מתעדכן. מכאן והלאה המשימה רצה לבד כל לילה.

### 5. באופק
בהגדרות, או מהטלפון, בשדה **קטלוג יוטיוב ב-GitHub**, כותבים `שם-המשתמש-שלכם/ofek-catalog`.

## ניהול מרכזי (לא חובה)
`catalog/follow.json` הוא רשימת הערוצים שהקטלוג עוקב אחריהם תמיד. אפשר לערוך אותו ישירות ב-GitHub:
- `"status": "approved"`: הסדרה מאושרת בכל המכשירים.
- `"status": "pending"`: הסדרה מוצעת במסך האישור.
- `"status": "rejected"`: הסדרה לא תוצע.

סדרות שהמשימה מגלה לבד נכנסות כ-`pending`. האישור נעשה במסך "סדרות חדשות לאישור" באופק, או מרכזית, על ידי הוספה ל-follow.json.

## מכסה
ריצה יומית משתמשת בכ-3,000 יחידות, מתוך 10,000 שגוגל נותנת בחינם ליום. החיפושים הם העיקר: 100 יחידות לכל חיפוש.
בלי מפתח המשימה עדיין רצה, אבל רק עוקבת אחרי הערוצים שב-follow.json דרך פידי ה-Atom, בלי גילוי.
