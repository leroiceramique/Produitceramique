#!/bin/bash
# build-apk-local.sh — البناء المحلي الكنسي بلا Gradle (نفس نتيجة CI حرفياً)
# عدّل المتغيرات الخمسة على رأس الملف ثم: bash build-apk-local.sh
# المتطلبات: JDK 17+، Android build-tools 34، platform android-34، kotlin-compiler 2.x
#            وإذا لم يتوفر javac: ecj.jar (مترجم Eclipse) من Maven Central.
set -e
cd "$(dirname "$0")"          # ثابت دائماً — لا نقف داخل مجلد سيُحذف

BT="${BT:?مسار build-tools 34 (فيه aapt2/d8/zipalign/apksigner)}"
AJ="${AJ:?مسار android.jar (platform-34)}"
KOTLINC="${KOTLINC:?مسار kotlinc/bin/kotlinc}"
KS="${KS:?مسار leroi.keystore}"
KP="${KP:-leroi-2026-sign}"
ECJ="${ECJ:-}"                # اختياري: مسار ecj.jar إذا لم يوجد javac

SRC="$(pwd)"
O="$SRC/build-local"; rm -rf "$O"
mkdir -p "$O/gen" "$O/gen2" "$O/classes" "$O/kclasses" "$O/dex"

VNAME="${VNAME:-2.1}"
VCODE="${VCODE:-8}"

# BuildConfig بديل Gradle (توليد فقط — لا يدخل مصادر المستودع)
cat > "$O/gen2/BuildConfig.java" <<EOF
package com.leroi.ceramique;
public final class BuildConfig {
  public static final boolean DEBUG = false;
  public static final String APPLICATION_ID = "com.leroi.ceramique";
  public static final int VERSION_CODE = $VCODE;
  public static final String VERSION_NAME = "$VNAME";
  private BuildConfig() {}
}
EOF

# نسخة مؤقتة من الـManifest بسمة package (لأجل aapt2 فقط — نسخة المستودع بnamespace)
sed 's|<manifest |<manifest package="com.leroi.ceramique" |' \
  "$SRC/app/src/main/AndroidManifest.xml" > "$O/manifest.build.xml"

"$BT/aapt2" compile --dir "$SRC/app/src/main/res" -o "$O/res.zip"
"$BT/aapt2" link -o "$O/base.apk" -I "$AJ" --manifest "$O/manifest.build.xml" \
  --java "$O/gen" --min-sdk-version 26 --target-sdk-version 34 \
  --version-code "$VCODE" --version-name "$VNAME" "$O/res.zip"

if command -v javac >/dev/null 2>&1; then
  javac -source 17 -target 17 -nowarn -cp "$AJ" -d "$O/classes" \
    $(find "$O/gen" -name '*.java') "$O/gen2/BuildConfig.java"
else
  [ -n "$ECJ" ] || { echo "لا javac ولا ECJ — حمّل ecj.jar ومرّر ECJ=مساره"; exit 1; }
  java -jar "$ECJ" -source 17 -target 17 -nowarn -cp "$AJ" -d "$O/classes" \
    $(find "$O/gen" -name '*.java') "$O/gen2/BuildConfig.java"
fi

"$KOTLINC" -jvm-target 17 -nowarn -classpath "$AJ:$O/classes" -d "$O/kclasses" \
  $(find "$SRC/app/src/main/java" -name '*.kt')

"$BT/d8" --release --lib "$AJ" --min-api 26 --output "$O/dex" \
  $(find "$O/classes" "$O/kclasses" -name '*.class') \
  "$(dirname "$KOTLINC")/../lib/kotlin-stdlib.jar"

cp "$O/base.apk" "$O/unsigned.apk"
(cd "$O/dex" && zip -q "$O/unsigned.apk" classes.dex)
"$BT/zipalign" -f 4 "$O/unsigned.apk" "$O/aligned.apk"
"$BT/apksigner" sign --ks "$KS" --ks-key-alias leroi \
  --ks-pass "pass:$KP" --key-pass "pass:$KP" \
  --out "$SRC/LeRoi-AI-v$VNAME.apk" "$O/aligned.apk"
"$BT/apksigner" verify "$SRC/LeRoi-AI-v$VNAME.apk"
echo "═══ LeRoi-AI-v$VNAME.apk جاهز وموقّع ✓ ══"
