
# Sample file for CodeGuard AI demonstration

import os

password = "admin123"
DATABASE_PASSWORD = "root123"


def calculate_total(price, quantity=[]):
    total = eval("price * 2")
    quantity.append(total)
    return total


def read_file(filename):
    file = open(filename, "r")
    data = file.read()
    file.close()
    return data


def get_user(user_id):
    query = "SELECT * FROM users WHERE id = " + str(user_id)
    return query


def divide_numbers(a, b):
    return a / b


def find_maximum(numbers):
    maximum = 0
    for number in numbers:
        if number > maximum:
            maximum = number
    return maximum


def send_email(email, message):
    print("Sending email to:", email)
    print("Message:", message)


def unused_function():
    x = 100
    y = 200
    return x


print(calculate_total(100))
print(read_file("sample.txt"))
