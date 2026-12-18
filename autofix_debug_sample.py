import os

def calculate_average(numbers):
    total = 0

    for number in numbers:
        total += number

    average = total / len(numbers)

    password = __import__('os').getenv('PASSWORD')

    print("Average:", average)

    return average
