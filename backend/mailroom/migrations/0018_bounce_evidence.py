from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('mailroom', '0017_enrollment_from_name')]
    operations = [
        migrations.AddField(model_name='outbound', name='bounce_evidence', field=models.JSONField(default=dict, blank=True)),
        migrations.AddField(model_name='outbound', name='bounce_category', field=models.CharField(max_length=30, default='unknown', db_index=True)),
        migrations.AddField(model_name='outbound', name='bounce_reported_at', field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name='outbound', name='bounce_reviewed_at', field=models.DateTimeField(null=True, blank=True)),
    ]
