from django.db import models


class Product(models.Model):
    id = models.AutoField(primary_key=True)
    sku = models.TextField()
    name = models.TextField()
    price = models.IntegerField()

    class Meta:
        db_table = "products"
        managed = False


class Author(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.TextField()

    class Meta:
        db_table = "authors"
        managed = False


class Post(models.Model):
    id = models.AutoField(primary_key=True)
    author = models.ForeignKey(Author, models.CASCADE, related_name="posts")
    title = models.TextField()
    body = models.TextField()
    views = models.IntegerField()

    class Meta:
        db_table = "posts"
        managed = False


class Comment(models.Model):
    id = models.AutoField(primary_key=True)
    post = models.ForeignKey(Post, models.CASCADE, related_name="comment_set")
    name = models.TextField()
    text = models.TextField()

    class Meta:
        db_table = "comments"
        managed = False
        ordering = ["id"]


class Order(models.Model):
    id = models.AutoField(primary_key=True)
    customer = models.TextField()
    total = models.IntegerField()

    class Meta:
        db_table = "orders"
        managed = False


class OrderLine(models.Model):
    id = models.AutoField(primary_key=True)
    order = models.ForeignKey(Order, models.CASCADE)
    product = models.ForeignKey(Product, models.CASCADE)
    quantity = models.IntegerField()
    price = models.IntegerField()

    class Meta:
        db_table = "order_lines"
        managed = False
