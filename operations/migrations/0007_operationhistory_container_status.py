from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('operations', '0006_legacy_operations_assigned'),
    ]

    operations = [
        migrations.AddField(
            model_name='operationhistory',
            name='container_status_after',
            field=models.CharField(blank=True, choices=[('EMPTY_IN_STORAGE', 'Vide au dépôt'), ('OUT_FOR_LOADING', 'Sorti pour chargement'), ('LOADED', 'Chargé'), ('SHIPPED', 'Expédié')], max_length=30, null=True, verbose_name='Statut du conteneur après'),
        ),
        migrations.AddField(
            model_name='operationhistory',
            name='container_status_before',
            field=models.CharField(blank=True, choices=[('EMPTY_IN_STORAGE', 'Vide au dépôt'), ('OUT_FOR_LOADING', 'Sorti pour chargement'), ('LOADED', 'Chargé'), ('SHIPPED', 'Expédié')], max_length=30, null=True, verbose_name='Statut du conteneur avant'),
        ),
    ]