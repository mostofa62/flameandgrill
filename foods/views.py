from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError
from django.db.models import Prefetch, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from payments.square import PaymentError, charge_square_order, create_cash_transaction
from payments.utils import get_payment_settings
from users.models import User
from siteconfig.utils import get_site_settings

from .cart import Cart
from .forms import CartAddForm, CheckoutForm
from .invoice import build_invoice_pdf, invoice_filename
from .models import Category, Food, Order, OrderItem
from .pagination import paginate


def _categories_with_foods(search=""):
    foods = Food.objects.filter(is_available=True).select_related("category")
    if search:
        foods = foods.filter(Q(name__icontains=search) | Q(description__icontains=search))
    return (
        Category.objects.filter(is_active=True)
        .order_by("sort_order", "name")
        .prefetch_related(Prefetch("foods", queryset=foods, to_attr="available_foods"))
    )


def home(request):
    search = request.GET.get("q", "").strip()
    categories = _categories_with_foods(search)
    popular = Food.objects.filter(is_available=True, is_popular=True).select_related("category")
    return render(
        request,
        "foods/home.html",
        {"categories": categories, "popular": popular, "search": search},
    )


def category_detail(request, slug):
    category = get_object_or_404(Category, slug=slug, is_active=True)
    search = request.GET.get("q", "").strip()
    foods = category.foods.filter(is_available=True).select_related("category")
    if search:
        foods = foods.filter(Q(name__icontains=search) | Q(description__icontains=search))
    return render(
        request,
        "foods/category_detail.html",
        {"category": category, "foods": foods, "search": search},
    )


def food_detail(request, slug):
    food = get_object_or_404(Food.objects.select_related("category"), slug=slug)
    form = CartAddForm(initial={"food": food.pk})
    related = Food.objects.filter(category=food.category, is_available=True).exclude(pk=food.pk)[:4]
    return render(request, "foods/food_detail.html", {"food": food, "form": form, "related": related})


@require_POST
def cart_add(request, food_id):
    food = get_object_or_404(Food, pk=food_id, is_available=True)
    form = CartAddForm({**request.POST.dict(), "food": food.pk})
    quantity = form.cleaned_data["quantity"] if form.is_valid() else 1
    Cart(request).add(food, quantity)
    messages.success(request, f"{food.name} added to your cart.")
    return redirect("foods:cart_detail")


@require_POST
def cart_update(request, food_id):
    cart = Cart(request)
    if "increase" in request.POST:
        quantity = cart.quantity_for(food_id) + 1
    elif "decrease" in request.POST:
        quantity = cart.quantity_for(food_id) - 1
    else:
        try:
            quantity = int(request.POST.get("quantity", 0))
        except (TypeError, ValueError):
            quantity = 0
    cart.set_quantity(food_id, quantity)
    return redirect("foods:cart_detail")


@require_POST
def cart_clear(request):
    Cart(request).clear()
    messages.info(request, "Your cart is now empty.")
    return redirect("foods:cart_detail")


def cart_detail(request):
    cart = Cart(request)
    if not cart:
        messages.info(request, "Your cart is empty - add something from the menu.")
    return render(request, "foods/cart_detail.html", {"cart": cart})


@require_POST
def cart_remove(request, food_id):
    Cart(request).remove(food_id)
    return redirect("foods:cart_detail")


def _square_checkout_context():
    """Public Square Web Payments SDK config for the checkout page (no secrets)."""
    try:
        sdk = get_payment_settings().square_sdk_config
    except DatabaseError:
        sdk = None
    if not sdk:
        return {"enabled": False}
    return {
        "enabled": True,
        "environment": sdk["environment"],
        "application_id": sdk["application_id"],
        "location_id": sdk["location_id"],
    }


def checkout(request):
    cart = Cart(request)
    if not cart:
        messages.warning(request, "Add at least one dish before checking out.")
        return redirect("foods:cart_detail")

    initial = {}
    if request.user.is_authenticated:
        initial = {
            "full_name": request.user.full_name or request.user.get_short_name(),
            "email": request.user.email,
            "phone": request.user.phone,
        }
    form = CheckoutForm(request.POST or None, initial=initial)
    square_checkout = _square_checkout_context()
    if request.method == "POST" and form.is_valid():
        order = form.save(commit=False)
        if request.user.is_authenticated:
            order.user = request.user
        else:
            order.user = User.objects.provision(order.email, full_name=order.full_name, phone=order.phone)
        order.status = Order.PENDING
        order.payment_status = Order.PAYMENT_UNPAID
        order.save()
        for line in cart.items:
            OrderItem.objects.create(
                order=order,
                food=line["food"],
                food_name=line["food"].name,
                quantity=line["quantity"],
                unit_price=line["food"].price,
            )

        try:
            if order.payment_method == Order.SQUARE:
                charge_square_order(order, form.cleaned_data["square_nonce"])
            else:
                create_cash_transaction(order)
        except PaymentError as exc:
            # Keep the failed attempt auditable, but cancel the order so it never reaches
            # the kitchen. The cart is untouched so the customer can retry or pick cash.
            order.status = Order.CANCELLED
            order.payment_status = Order.PAYMENT_FAILED
            order.save(update_fields=["status", "payment_status", "updated_at"])
            form.add_error("payment_method", str(exc))
            messages.error(request, f"Payment failed: {exc}")
            return render(
                request,
                "foods/checkout.html",
                {"cart": cart, "form": form, "square_checkout": square_checkout},
            )

        cart.clear()
        if order.is_delivery:
            detail = f"We will call {order.phone} before the rider leaves."
        elif order.fulfillment_method == Order.TAKEAWAY:
            detail = f"Coming in about {order.arrival_minutes} minutes - we will pack it to collect."
        else:
            detail = f"Coming in about {order.arrival_minutes} minutes - we will hold a table for you."
        messages.success(request, f"Order {order.reference} confirmed. {detail}")
        return redirect("foods:order_detail", reference=order.reference)

    return render(
        request,
        "foods/checkout.html",
        {"cart": cart, "form": form, "square_checkout": square_checkout},
    )


def order_detail(request, reference):
    order = get_object_or_404(Order.objects.prefetch_related("items__food"), reference=reference)
    return render(request, "foods/order_detail.html", {"order": order})


def order_invoice(request, reference):
    """The same order as a PDF the customer can keep and print whenever they like."""
    order = get_object_or_404(Order.objects.prefetch_related("items__food"), reference=reference)
    response = HttpResponse(build_invoice_pdf(order), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{invoice_filename(order)}"'
    return response


@login_required
def my_orders(request):
    """This account's order history: searchable, newest first, one signed cursor at a time."""
    search = request.GET.get("q", "").strip()
    setting = get_site_settings()
    sizes = setting.page_sizes
    per_page = request.GET.get("per")
    if per_page not in [str(size) for size in sizes]:
        per_page = str(setting.default_page_size)
    per_page = int(per_page)

    orders = Order.objects.filter(user=request.user)
    if search:
        orders = orders.filter(
            Q(reference__icontains=search)
            | Q(full_name__icontains=search)
            | Q(phone__icontains=search)
            | Q(items__food_name__icontains=search)
        ).distinct()
    orders = orders.prefetch_related("items__food")
    page = paginate(request, orders, per_page)
    return render(
        request,
        "foods/my_orders.html",
        {
            "orders": page.items,
            "page": page,
            "search": search,
            "sizes": sizes,
            "per_page": per_page,
            "total": orders.count(),
        },
    )
