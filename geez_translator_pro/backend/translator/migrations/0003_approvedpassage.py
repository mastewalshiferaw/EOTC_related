from django.db import migrations, models


APPROVED_AMHARIC = """አባታችን ሆይ በሰማያት የምትኖር ስምህ ይቀደስ።
መንግሥትህ ትምጣ።
ፈቃድህ በሰማይ እንደሆነች እንዲሁም በምድር ትሁን።
የዕለት እንጀራችንን ስጠን ለዛሬ።
በደላችንንም ይቅር በለን እኛም የበደሉንን ይቅር እንደምንል።
አቤቱ ወደ ፈተናም አታግባን ከክፉ ሁሉ አድነን እንጂ።
መንግሥት ያንተ ናትና ኃይል ክብር ምስጋና ለዘላለሙ አሜን።"""

GE_EZ_VARIANT_1 = """አቡነ ዘበሰማያት ይቀደስ ስምከ።
ትምጣ መንግሥትከ።
ይሁን ፈቃድከ ከመ አብረ ሰማይ ውስተ ዝንቡእ እንዘ በምድር።
የዕለተ እንጀራነ ስጠን ዛሬ።
ወይቅር ለነ ኃጣውኢነ እንዘ እንም ይቅር ንሕን ወለ ያገቡን።
ወኢትአግብነን እነ ወደ ፈተና።
አላ አድነን እምኩሉ እኩል።
አሜን።"""

GE_EZ_VARIANT_2 = """አቡነ ዘበሰማያት፡ ይቀደስ ስምከ፡
ትምጣ መንግሥትከ፡
ይሁን ፈቃድከ በሰማይ እንደ ሆነች እንዲሁም በምድር፡
የዕለት እንጀራነ ስጠን ለዛሬ፡
ወይቅር ለነ ኃጣውኢነ እንዘ እንም ይቅር ንሕን ወለ ያገቡን፡
ወኢትአግብነን ወደ ፈተና፡
አላ አድነን እምኩሉ እኩል፡
አሜን።"""

GE_EZ_VARIANT_3 = """አቡነ ዘበሰማያት፡ ይቀደስ ስምከ።
ትምጣ መንግሥትከ።
ፈቃድከ በሰማይ እንደሆነች እንዲሁም በምድር ትሁን።
የዕለት እንጀራነ ስጠን ለዛሬ።
ወይቅር ለነ ኃጣውኢነ እንዘ እንም ይቅር እንደምንል።
አቤቱ ወደ ፈተናም ኢትአግብነን እምኩሉ እኩል አድነን እንጂ።
መንግሥት ያንተ ናትና ኃይል ክብር ምስጋና ለዘላለሙ አሜን።"""

LORD_S_PRAYER_SIGNATURE = (
    "አቡነ ዘበሰማያት ይቀደስ ስምከ መንግሥትከ ፈቃድከ "
    "እንጀራነ ኃጣውኢነ አሜን"
)


def seed_approved_passages(apps, schema_editor):
    ApprovedPassage = apps.get_model("translator", "ApprovedPassage")
    rows = [
        (
            "The Lord's Prayer (EOTC Ge'ez — Matthew 6:9-13)",
            "Ge'ez",
            "Amharic",
            GE_EZ_VARIANT_1,
            APPROVED_AMHARIC,
            LORD_S_PRAYER_SIGNATURE,
        ),
        (
            "The Lord's Prayer (EOTC Ge'ez — variant 2)",
            "Ge'ez",
            "Amharic",
            GE_EZ_VARIANT_2,
            APPROVED_AMHARIC,
            LORD_S_PRAYER_SIGNATURE,
        ),
        (
            "The Lord's Prayer (EOTC Ge'ez — with doxology)",
            "Ge'ez",
            "Amharic",
            GE_EZ_VARIANT_3,
            APPROVED_AMHARIC,
            LORD_S_PRAYER_SIGNATURE,
        ),
        (
            "The Lord's Prayer — Approved Amharic (verbatim guard)",
            "Amharic",
            "Amharic",
            APPROVED_AMHARIC,
            APPROVED_AMHARIC,
            "አባታችን ይቀደስ እንጀራችንን አሜን",
        ),
    ]
    for title, source_lang, target_lang, source_text, approved_translation, signature in rows:
        ApprovedPassage.objects.update_or_create(
            title=title,
            source_lang=source_lang,
            target_lang=target_lang,
            defaults={
                "source_text": source_text,
                "approved_translation": approved_translation,
                "signature_terms": signature,
                "notes": "Human-verified church-approved Amharic wording.",
            },
        )


def remove_approved_passages(apps, schema_editor):
    ApprovedPassage = apps.get_model("translator", "ApprovedPassage")
    ApprovedPassage.objects.filter(
        title__startswith="The Lord's Prayer"
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("translator", "0002_translationcache"),
    ]

    operations = [
        migrations.CreateModel(
            name="ApprovedPassage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255)),
                ("source_lang", models.CharField(default="Ge'ez", max_length=50)),
                ("target_lang", models.CharField(max_length=50)),
                ("source_text", models.TextField()),
                ("approved_translation", models.TextField()),
                ("signature_terms", models.CharField(blank=True, help_text="Space-separated distinctive tokens; at least 2 must appear for a fuzzy match.", max_length=500)),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "ordering": ["title"],
                "unique_together": {("title", "source_lang", "target_lang")},
            },
        ),
        migrations.RunPython(seed_approved_passages, remove_approved_passages),
    ]
