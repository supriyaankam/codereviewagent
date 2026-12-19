import os

def calculate_average(numbers):
    total = 0
    for n in numbers:
        total += n
    return total / len(numbers)

def get_user_data(user):
    password = "admin123"
    print("User:", user)
    return password

result = calculate_average([])
print(result)
