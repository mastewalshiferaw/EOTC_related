from django.contrib import admin

from .models import ApprovedPassage


@admin.register(ApprovedPassage)
class ApprovedPassageAdmin(admin.ModelAdmin):
    list_display = ('title', 'source_lang', 'target_lang', 'updated_at')
    list_filter = ('source_lang', 'target_lang')
    search_fields = ('title', 'source_text', 'approved_translation', 'signature_terms')
    readonly_fields = ('created_at', 'updated_at')
    description = "Human-verified canonical translations served verbatim (never LLM-generated)."
