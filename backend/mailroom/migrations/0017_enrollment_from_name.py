from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('mailroom', '0016_enrollment_from_email')]
    operations = [migrations.AddField(model_name='enrollment', name='from_name', field=models.CharField(blank=True, default='', max_length=200))]
