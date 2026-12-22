import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fleet', '0004_trailer'),
        ('logistics', '0002_alter_booking_dossier'),
        ('operations', '0004_alter_transportoperation_bt_number'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Keep existing dates: rename, never drop and re-add.
        migrations.RenameField(
            model_name='transportoperation',
            old_name='operation_date',
            new_name='planned_start_at',
        ),
        migrations.AlterField(
            model_name='transportoperation',
            name='planned_start_at',
            field=models.DateTimeField(verbose_name='Date et heure prévues de début'),
        ),
        migrations.AlterModelOptions(
            name='transportoperation',
            options={
                'ordering': ['-planned_start_at'],
                'verbose_name': 'Opération de transport',
                'verbose_name_plural': 'Opérations de transport',
            },
        ),
        migrations.AddField(
            model_name='transportoperation',
            name='planned_end_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Date et heure prévues de fin'),
        ),
        migrations.AddField(
            model_name='transportoperation',
            name='actual_started_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Date et heure réelles de début'),
        ),
        migrations.AddField(
            model_name='transportoperation',
            name='actual_ended_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Date et heure réelles de fin'),
        ),
        migrations.AddField(
            model_name='transportoperation',
            name='flow',
            field=models.CharField(choices=[('IMPORT', 'Import'), ('EXPORT', 'Export')], max_length=10, null=True, verbose_name='Import / Export'),
        ),
        migrations.AddField(
            model_name='transportoperation',
            name='status',
            field=models.CharField(choices=[('PLANNED', 'Planifiée'), ('ASSIGNED', 'Affectée'), ('IN_PROGRESS', 'En cours'), ('COMPLETED', 'Terminée'), ('CANCELLED', 'Annulée')], default='PLANNED', max_length=20, verbose_name='Statut'),
        ),
        migrations.AddField(
            model_name='transportoperation',
            name='booking_container',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='transport_operations', to='logistics.bookingcontainer', verbose_name='Conteneur du Booking'),
        ),
        migrations.AddField(
            model_name='transportoperation',
            name='updated_at',
            field=models.DateTimeField(auto_now=True, default=django.utils.timezone.now, verbose_name='Date de modification'),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name='transportoperation',
            name='created_at',
            field=models.DateTimeField(auto_now_add=True, verbose_name='Date de création'),
        ),
        migrations.AlterField(
            model_name='transportoperation',
            name='container',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='transport_operations', to='logistics.container', verbose_name='Conteneur'),
        ),
        migrations.AlterField(
            model_name='transportoperation',
            name='vehicle',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='transport_operations', to='fleet.vehicle', verbose_name='Camion'),
        ),
        migrations.AlterField(
            model_name='transportoperation',
            name='driver',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='transport_operations', to='fleet.driver', verbose_name='Chauffeur'),
        ),
        migrations.AlterField(
            model_name='transportoperation',
            name='departure',
            field=models.CharField(blank=True, max_length=255, verbose_name='Lieu de départ'),
        ),
        migrations.AlterField(
            model_name='transportoperation',
            name='destination',
            field=models.CharField(blank=True, max_length=255, verbose_name='Destination'),
        ),
        migrations.CreateModel(
            name='OperationHistory',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('previous_status', models.CharField(blank=True, choices=[('PLANNED', 'Planifiée'), ('ASSIGNED', 'Affectée'), ('IN_PROGRESS', 'En cours'), ('COMPLETED', 'Terminée'), ('CANCELLED', 'Annulée')], max_length=20, null=True, verbose_name='Statut précédent')),
                ('new_status', models.CharField(choices=[('PLANNED', 'Planifiée'), ('ASSIGNED', 'Affectée'), ('IN_PROGRESS', 'En cours'), ('COMPLETED', 'Terminée'), ('CANCELLED', 'Annulée')], max_length=20, verbose_name='Nouveau statut')),
                ('changed_at', models.DateTimeField(default=django.utils.timezone.now, verbose_name='Date du changement')),
                ('notes', models.TextField(blank=True, verbose_name='Observations')),
                ('changed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='operation_status_changes', to=settings.AUTH_USER_MODEL, verbose_name='Utilisateur')),
                ('operation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='history', to='operations.transportoperation', verbose_name='Opération')),
            ],
            options={
                'verbose_name': "Historique d'opération",
                'verbose_name_plural': 'Historiques des opérations',
                'db_table': 'operations_operation_history',
                'ordering': ['-changed_at'],
            },
        ),
        migrations.AddConstraint(
            model_name='transportoperation',
            constraint=models.CheckConstraint(condition=models.Q(('planned_end_at__isnull', True), ('planned_end_at__gt', models.F('planned_start_at')), _connector='OR'), name='operation_end_after_start'),
        ),
        migrations.AddConstraint(
            model_name='transportoperation',
            constraint=models.CheckConstraint(condition=models.Q(('actual_ended_at__isnull', True), ('actual_started_at__isnull', False), _connector='OR'), name='operation_actual_end_requires_start'),
        ),
        migrations.AddConstraint(
            model_name='transportoperation',
            constraint=models.CheckConstraint(condition=models.Q(('actual_ended_at__isnull', True), ('actual_ended_at__gte', models.F('actual_started_at')), _connector='OR'), name='operation_actual_end_after_start'),
        ),
    ]