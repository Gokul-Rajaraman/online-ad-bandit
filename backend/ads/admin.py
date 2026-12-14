from django.contrib import admin

from ads.models import Arm, ArmPause, Click, Creative, Dismissal, Experiment, Impression, Visitor


@admin.register(Experiment)
class ExperimentAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "kind", "status", "scenario", "bot_rate", "created_at")
    list_filter = ("kind", "status")


@admin.register(Arm)
class ArmAdmin(admin.ModelAdmin):
    list_display = ("id", "label", "photo_type", "style")


@admin.register(Creative)
class CreativeAdmin(admin.ModelAdmin):
    list_display = ("path", "arm", "width", "height")
    list_filter = ("arm",)


@admin.register(Impression)
class ImpressionAdmin(admin.ModelAdmin):
    list_display = ("id", "experiment", "arm", "position", "served_at", "reward", "dismissed")
    list_filter = ("experiment", "arm", "position", "reward", "dismissed")
    date_hierarchy = "served_at"


@admin.register(Click)
class ClickAdmin(admin.ModelAdmin):
    list_display = ("impression", "clicked_at", "delay_ms", "late")
    list_filter = ("late",)


admin.site.register(Dismissal)
admin.site.register(Visitor)
admin.site.register(ArmPause)
