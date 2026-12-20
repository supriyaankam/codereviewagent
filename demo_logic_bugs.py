"""Intentional logic/runtime bugs for CodeGuard AI demonstration."""

def divide_numbers(a, b):
    # Bug: division by zero is not handled.
    return a / b

def find_maximum(numbers):
    # Bug: returns 0 for a list containing only negative numbers.
    maximum = 0
    for number in numbers:
        if number > maximum:
            maximum = number
    return maximum

def get_item(items, index):
    # Bug: index may be outside the valid range.
    return items[index]

def average(values):
    # Bug: empty input causes ZeroDivisionError.
    return sum(values) / len(values)

if __name__ == "__main__":
    print("maximum:", find_maximum([-8, -3, -10]))
    print("divide:", divide_numbers(10, 0))
