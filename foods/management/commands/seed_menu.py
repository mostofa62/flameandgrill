from decimal import Decimal

from django.core.management.base import BaseCommand

from foods.models import Category, Food

MENU = {
    "Charcoal Grill": (
        "Slow-cooked over live charcoal",
        [
            ("Smoked Beef Brisket", Decimal("620.00"), "Twelve-hour smoked brisket sliced thick, served with pickled onion.", True, 25),
            ("Flame Grilled Chicken Quarter", Decimal("340.00"), "Marinated quarter leg char-grilled with chili-lime butter.", True, 20),
            ("Seekh Kebab Platter", Decimal("480.00"), "Minced beef kebabs with grilled tomato and mint chutney.", False, 18),
            ("Grilled Prawn Skewers", Decimal("720.00"), "Tiger prawns brushed with garlic-lemongrass glaze.", False, 15),
        ],
    ),
    "Burgers & Sandwiches": (
        "Toasted buns, hand-pressed patties",
        [
            ("Double Smash Burger", Decimal("420.00"), "Two beef patties, cheddar, house sauce and crispy onion.", True, 15),
            ("Flame Grill Chicken Burger", Decimal("350.00"), "Char-grilled chicken breast, slaw and smoked mayo.", False, 15),
            ("Grilled Veggie Sandwich", Decimal("260.00"), "Courgette, pepper, halloumi and basil pesto on ciabatta.", False, 12),
        ],
    ),
    "Sides": (
        "Built for sharing",
        [
            ("Skin-On Fries", Decimal("150.00"), "Sea-salt fries with smoked paprika dust.", False, 8),
            ("Grilled Corn Butter", Decimal("120.00"), "Charred corn cob tossed in garlic-herb butter.", False, 10),
            ("Coleslaw", Decimal("90.00"), "Cabbage, carrot and buttermilk dressing.", False, 5),
            ("Peri Peri Onion Rings", Decimal("180.00"), "Beer-battered rings with peri peri dip.", True, 10),
        ],
    ),
    "Beverages": (
        "Cold pressed and fizzy",
        [
            ("Fresh Lime Soda", Decimal("80.00"), "Sweet or salted, made to order.", False, 5),
            ("Iced Lemon Tea", Decimal("90.00"), "Brewed black tea with lemon.", False, 5),
            ("Mango Lassi", Decimal("150.00"), "Thick yoghurt smoothie with himsagar mango.", True, 6),
        ],
    ),
    "Desserts": (
        "Sweet finish",
        [
            ("Molten Chocolate Cake", Decimal("230.00"), "Warm centre, vanilla ice cream scoop.", False, 12),
            ("Grilled Pineapple Honey", Decimal("190.00"), "Char-grilled pineapple with honey and cinnamon.", False, 8),
        ],
    ),
}


class Command(BaseCommand):
    help = "Create the Flame & Grill categories and dishes."

    def handle(self, *args, **options):
        created_foods = 0
        for order, (category_name, (description, dishes)) in enumerate(MENU.items(), start=1):
            category, _ = Category.objects.update_or_create(
                name=category_name,
                defaults={"description": description, "sort_order": order, "is_active": True},
            )
            for name, price, blurb, popular, prep_time in dishes:
                _, created = Food.objects.update_or_create(
                    name=name,
                    category=category,
                    defaults={
                        "price": price,
                        "description": blurb,
                        "is_popular": popular,
                        "is_available": True,
                        "prep_time_minutes": prep_time,
                    },
                )
                created_foods += int(created)

        total_categories = Category.objects.count()
        total_foods = Food.objects.count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Menu seeded: {total_categories} categories, {total_foods} dishes ({created_foods} newly added)."
            )
        )
