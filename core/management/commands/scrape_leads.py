"""Crawl zivefirmy.cz and upsert the results into the Lead table.

Examples:
    # Scrape the default listing, pages 1 through 3
    python manage.py scrape_leads --from-page 1 --to-page 3

    # Scrape a category listing, pages 2 through 5
    python manage.py scrape_leads "https://www.zivefirmy.cz/auto-moto_t897/" --from-page 2 --to-page 5

    # Scrape one specific company profile
    python manage.py scrape_leads "https://www.zivefirmy.cz/some-company_f123456" --single
"""
from django.core.management.base import BaseCommand, CommandError

from core import scraper


class Command(BaseCommand):
    help = "Scrape zivefirmy.cz and upsert companies into the Lead table."

    def add_arguments(self, parser):
        parser.add_argument(
            "url",
            nargs="?",
            default=scraper.DEFAULT_URL,
            help=f"Listing URL (category/filter) or a single company profile URL "
                 f"(default: {scraper.DEFAULT_URL})",
        )
        parser.add_argument(
            "--from-page", type=int, default=1,
            help="First listing page to crawl (default 1)",
        )
        parser.add_argument(
            "--to-page", type=int, default=5,
            help="Last listing page to crawl, inclusive (default 5)",
        )
        parser.add_argument(
            "--delay", type=float, default=2.0,
            help="Delay between requests in seconds (default 2)",
        )
        parser.add_argument(
            "--single", action="store_true",
            help="Treat the URL as a single company profile",
        )

    def handle(self, *args, **options):
        from_page = options["from_page"]
        to_page = options["to_page"]
        if from_page < 1 or to_page < 1:
            raise CommandError("--from-page and --to-page must be >= 1")
        if from_page > to_page:
            raise CommandError("--from-page must be <= --to-page")

        stats = scraper.crawl(
            start_url=options["url"],
            from_page=from_page,
            to_page=to_page,
            delay=options["delay"],
            single=options["single"],
            log=lambda msg: self.stdout.write(str(msg)),
        )
        self.stdout.write(self.style.SUCCESS(
            f"Hotovo: {stats['scraped']} firem zpracováno "
            f"(nových {stats['NEW']}, aktualizováno {stats['UPDATED']}, "
            f"beze změny {stats['UNCHANGED']})."
        ))
