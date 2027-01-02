from decimal import Decimal

from django.core.management.base import BaseCommand

from foods.models import Category, Food

MENU = {
    "Snacks": (
        "Quick bites to start",
        [
            ("Chicken Lollipop (4 pcs)", Decimal("11.99"), "with Thyme & Garlic Aioli.", "", False, 10),
            ("Chicken Wings (4 pcs)", Decimal("9.99"), "(Marinated in Honey soy or Herbs, chilli and Garlic). with Smoky Buffalo Chilli Sauce.", "", False, 12),
            ("Chatpati", Decimal("7.99"), "Chaat, Tangy chickpea chaat with chutneys and spices.", "", False, 8),
            ("Fuchka (Pani Puri) 10 pcs", Decimal("9.99"), "Crispy shells filled with spicy tangy water.", "", False, 8),
            ("Samosa (2 pcs)", Decimal("5.00"), "Crispy pastry filled with spiced vegetables served with mint chutney.", "", False, 8),
        ],
    ),
    "Charcoal Kebabs": (
        "Charcoal-grilled kebabs",
        [
            ("Garlic Chicken Kebab", Decimal("15.95"), "Grilled chicken marinated with garlic and herbs.", "Naan, Salad & Sauce Included", False, 18),
            ("Chicken Tikka Kebab", Decimal("15.95"), "Tender, spice marinated chicken, charcoal-grilled to perfection.", "Naan, Salad & Sauce Included", False, 18),
            ("Chilli Chicken Kebab", Decimal("15.95"), "Spicy grilled chicken with chilli and herbs.", "Naan, Salad & Sauce Included", False, 18),
            ("Achari Chicken Kebab", Decimal("15.95"), "Tangy chicken kebab with pickle spices.", "Naan, Salad & Sauce Included", False, 18),
            ("Afghani Chicken Kebab", Decimal("15.95"), "Mild creamy Afghan-style grilled chicken.", "Naan, Salad & Sauce Included", False, 18),
            ("Chicken 65 Kebab", Decimal("15.95"), "Charcoal grille, with South Indian aromatic spices.", "Naan, Salad & Sauce Included", False, 18),
        ],
    ),
    "Lamb Kebabs": (
        "Tender lamb, grilled over charcoal",
        [
            ("Lamb Boti Kebab", Decimal("16.95"), "Tender lamb cubes infused with fresh herbs and spices.", "Naan, Salad & Sauce Included", False, 20),
            ("Lamb Seekh Kebab", Decimal("16.95"), "Spiced minced lamb, charcoal-grilled with aromatic herbs.", "Naan, Salad & Sauce Included", False, 20),
        ],
    ),
    "Wraps": (
        "Freshly wrapped and sauced",
        [
            ("Chicken Wrap", Decimal("13.50"), "Lettuce, tomato, onion and sauce.", "", False, 12),
            ("Lamb Wrap", Decimal("16.95"), "Lettuce, tomato, onion and sauce.", "", False, 12),
        ],
    ),
    "Fish": (
        "From the grill and the sea",
        [
            ("Fish of the Day - (Barramundi)", Decimal("17.95"), "Chef's special.", "", False, 15),
        ],
    ),
    "Vegetarian": (
        "Hearty vegetarian plates",
        [
            ("Smokehouse Eggplant Parma", Decimal("15.99"), "Golden eggplant topped with melted mozzarella and roasted Roma tomatoes, served with French couscous, French fries and salad.", "", False, 18),
            ("Fried Rice", Decimal("12.99"), "Fragrant fried rice with fresh seasonal vegetables and fried egg.", "", False, 12),
        ],
    ),
    "Noodles": (
        "Wok-tossed noodles",
        [
            ("Char Kway Teow", Decimal("14.99"), "Stir-fried flat rice noodles with prawns, fish cake, egg, crisp bean sprouts, and aromatic herbs.", "", False, 15),
            ("Mee Goreng", Decimal("14.99"), "Wok-fried Hokkien noodles with prawns, fresh tomatoes, potatoes, egg, bean curd, and bean sprouts.", "", False, 15),
        ],
    ),
    "Kids Meal": (
        "For the little ones",
        [
            ("Chicken nuggets & chips", Decimal("8.00"), "", "Sauce included", False, 10),
            ("Chicken wings and Chips", Decimal("8.00"), "", "Sauce included", False, 12),
            ("Bowl of Chips", Decimal("4.95"), "", "Sauce included", False, 8),
        ],
    ),
    "Dessert": (
        "Sweet finish",
        [
            ("Traditional Rice Pudding (Firni)", Decimal("6.00"), "with Pistachios.", "", False, 5),
            ("Gulab Jamun (2pcs)", Decimal("5.00"), "", "", False, 5),
            ("Bibikhana Pitha", Decimal("6.00"), "Traditional Bangladeshi sweet rice cake with coconut & jaggery.", "", False, 5),
        ],
    ),
    "Rice": (
        "Rice dishes and specials",
        [
            ("Nasi Goreng", Decimal("15.95"), "Indonesian fried rice with chicken skewers, fried egg, fresh cucumber and tomato.", "", False, 15),
            ("Smokehouse (Special Fried Rice)", Decimal("14.95"), "Fried rice topped with golden fried chicken, fried egg, fresh cucumber and tomato.", "", False, 15),
        ],
    ),
    "Drinks": (
        "Cold drinks and tea",
        [
            ("Soft Drinks", Decimal("2.50"), "", "", False, 2),
            ("Juices", Decimal("2.50"), "", "", False, 2),
            ("Water", Decimal("2.50"), "", "", False, 1),
            ("Tea", Decimal("2.50"), "", "If you buy a main meal, you get tea free!", False, 3),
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
            for name, price, blurb, serving_note, popular, prep_time in dishes:
                defaults = {
                    "price": price,
                    "description": blurb,
                    "is_popular": popular,
                    "is_available": True,
                    "prep_time_minutes": prep_time,
                }
                # Backward-compatible if serving_note exists on the model.
                if any(f.name == "serving_note" for f in Food._meta.get_fields()):
                    defaults["serving_note"] = serving_note
                else:
                    # Preserve the note in description if the field is not present.
                    if serving_note and serving_note not in (blurb or ""):
                        defaults["description"] = (blurb + ("\n\n" if blurb else "") + serving_note).strip()
                _, created = Food.objects.update_or_create(
                    name=name,
                    category=category,
                    defaults=defaults,
                )
                created_foods += int(created)

        total_categories = Category.objects.count()
        total_foods = Food.objects.count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Menu seeded: {total_categories} categories, {total_foods} dishes ({created_foods} newly added)."
            )
        )
