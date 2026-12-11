from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('agents', '0005_screening_threshold_defaults')]

    operations = [
        migrations.AlterField(
            model_name='agentrun',
            name='status',
            field=models.CharField(
                choices=[('queued', 'Queued'), ('running', 'Running'), ('completed', 'Completed'), ('failed', 'Failed')],
                default='running', max_length=20,
            ),
        ),
    ]
