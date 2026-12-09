from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from Railway_Admin.models import TrainDriverInformation, TrainInformation


BANGLADESHI_DRIVER_NAMES = (
    "Abdul Karim",
    "Rafiqul Islam",
    "Mizanur Rahman",
    "Shahidul Islam",
    "Nurul Huda",
    "Abdul Mannan",
    "Mahbubur Rahman",
    "Abdur Razzak",
    "Aminul Islam",
    "Jahangir Alam",
    "Hafizur Rahman",
    "Sajjad Hossain",
    "Anwar Hossain",
    "Abdul Jalil",
    "Kamal Uddin",
    "Shamsul Haque",
    "Tariqul Islam",
    "Faruk Hossain",
    "Abdul Matin",
    "Habibur Rahman",
    "Monirul Islam",
    "Mokbul Hossain",
    "Iqbal Hossain",
    "Abdul Aziz",
    "Akbar Hossain",
    "Saidur Rahman",
    "Nazrul Islam",
    "Bashir Ahmed",
    "Shafiqul Islam",
    "Ruhul Amin",
    "Abdul Kader",
    "Saidul Islam",
    "Babul Mia",
    "Masud Rana",
    "Khalilur Rahman",
    "Mohammad Ali",
    "Abdus Salam",
    "Fazlul Karim",
    "Rashidul Islam",
    "Shah Alam",
    "Abdul Latif",
    "Sultan Ahmed",
    "Alamgir Hossain",
    "Sohel Rana",
    "Badrul Alam",
    "Abdul Gafur",
    "Moinul Islam",
    "Enamul Haque",
    "Alamgir Kabir",
    "Abdul Quddus",
)


class Command(BaseCommand):
    help = "Ensure every train has a driver record with a Bangladeshi-style name."

    def handle(self, *args, **options):
        created_count = 0
        updated_count = 0
        with transaction.atomic():
            for train in TrainInformation.objects.order_by("pk"):
                license_number = f"DEMO-LIC-{train.pk:06d}"
                generated_driver = TrainDriverInformation.objects.filter(
                    train=train,
                    license_number=license_number,
                ).first()
                driver_name = BANGLADESHI_DRIVER_NAMES[
                    (train.pk - 1) % len(BANGLADESHI_DRIVER_NAMES)
                ]

                if generated_driver:
                    if generated_driver.driver_name != driver_name:
                        generated_driver.driver_name = driver_name
                        generated_driver.save(update_fields=["driver_name"])
                        updated_count += 1
                    continue

                if TrainDriverInformation.objects.filter(train=train).exists():
                    continue
                if TrainDriverInformation.objects.filter(
                    license_number=license_number
                ).exists():
                    raise CommandError(
                        f"License number {license_number} is already assigned."
                    )

                TrainDriverInformation.objects.create(
                    train=train,
                    driver_name=driver_name,
                    license_number=license_number,
                    contact_number=f"{train.pk:011d}",
                )
                created_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Created {created_count} missing driver(s) and updated "
                f"{updated_count} generated driver name(s)."
            )
        )
