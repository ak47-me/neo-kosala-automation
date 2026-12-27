# Neo-Kosala Automation — Rochak Tales (`ak47-me/neo-kosala-automation`)

**Neo-Kosala (रामायण 2099)** — **Rochak Tales** की साइबरपंक रामायण एनिमे सीरीज़ का डायरेक्ट Google Drive → Instagram + Facebook ऑटोमेशन रिपो।

## कैसे काम करता है?
- **स्रोत (Google Drive):** `Rochak Tale Auto` फ़ोल्डर (`1v5oYtTwZTeByUpusmrUECNvuZrIe-M_P`, *Anyone with the link: Viewer*)।
- **Instagram (`@rochak.tales`) + Facebook (`rochak tales`):** `.github/workflows/neo_kosala.yml` रोज़ **12:15 PM IST** और **6:15 PM IST** पर `drive_to_meta.py` चलाकर Drive की असली MP4 वीडियो (और मिलती हुई कवर PNG/JPG) बिना किसी टेम्पलेट बदलाव के सीधे पब्लिश करता है।
- **YouTube (`@rochak-tale`):** Make.com अलग से संभालता है (उसे टच नहीं किया गया है)।

## मुख्य फ़ाइलें
- `story_bible/neo_kosala_bible.json` — पूरा वर्ल्ड बाइबल, कलर पैलेट, विज़ुअल स्टाइल, लोकेशन प्रॉम्प्ट्स, और **सभी 5 कैरेक्टर्स (`RAGHAV`, `LAKSHYA`, `SIYA`, `DASHANAN`, `KAIKEYI`)** के इमेज-जनरेशन प्रॉम्प्ट्स।
- `drive_to_meta.py` — डायरेक्ट Google Drive सिंक स्क्रिप्ट।
- `episodes/posted_drive_ids.json` — पहले से पोस्ट हो चुकी Drive वीडियो IDs (ताकि डुप्लीकेट पोस्ट न हो)।
- `.github/workflows/neo_kosala.yml` — ऑटोमेशन वर्कफ़्लो (सभी GitHub Secrets सुरक्षित हैं)।

> पुराने टेम्पलेट इंजन (`generate_series.py`, `render_short.py`, पुराने बैकग्राउंड्स और पुरानी स्क्रिप्ट फ़ाइलें) हटा दिए गए हैं ताकि गलती से भी कभी पुरानी स्टाइल की वीडियो न बन पाए।
