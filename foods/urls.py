from django.urls import path

from . import views

app_name = "foods"

urlpatterns = [
    path("", views.home, name="home"),
    path("menu/<slug:slug>/", views.category_detail, name="category_detail"),
    path("dish/<slug:slug>/", views.food_detail, name="food_detail"),
    path("cart/", views.cart_detail, name="cart_detail"),
    path("cart/add/<int:food_id>/", views.cart_add, name="cart_add"),
    path("cart/update/<int:food_id>/", views.cart_update, name="cart_update"),
    path("cart/remove/<int:food_id>/", views.cart_remove, name="cart_remove"),
    path("cart/clear/", views.cart_clear, name="cart_clear"),
    path("checkout/", views.checkout, name="checkout"),
    path("orders/", views.my_orders, name="my_orders"),
    path("orders/<str:reference>/", views.order_detail, name="order_detail"),
    path("orders/<str:reference>/invoice.pdf", views.order_invoice, name="order_invoice"),
]
