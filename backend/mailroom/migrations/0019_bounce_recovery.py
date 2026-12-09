from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('mailroom', '0018_bounce_evidence')]
    operations = [
        migrations.AddField(model_name='outbound', name='recovery_state', field=models.CharField(max_length=20, default='idle', db_index=True)),
        migrations.AddField(model_name='outbound', name='recovery_started_at', field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name='outbound', name='recovery_message', field=models.CharField(max_length=600, blank=True)),
    ]
