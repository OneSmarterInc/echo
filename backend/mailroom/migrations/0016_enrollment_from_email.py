from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('mailroom', '0015_campaigntestbatch')]
    operations = [migrations.AddField(model_name='enrollment', name='from_email', field=models.EmailField(blank=True, default='', max_length=254))]
