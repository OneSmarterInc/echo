from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('mailroom', '0013_campaign_deleted_at')]
    operations = [
        migrations.AddField(
            model_name='sendreservation',
            name='campaign',
            field=models.ForeignKey(
                null=True,
                blank=True,
                on_delete=django.db.models.deletion.PROTECT,
                to='mailroom.campaign',
            ),
        ),
        migrations.AddField(
            model_name='sendreservation',
            name='step',
            field=models.PositiveSmallIntegerField(null=True, blank=True),
        ),
        migrations.AddIndex(
            model_name='sendreservation',
            index=models.Index(
                fields=['sender', 'campaign', 'step', 'reserved_at'],
                name='reservation_step_time_idx',
            ),
        ),
    ]
