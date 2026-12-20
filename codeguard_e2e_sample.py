
import os
import subprocess
import hashlib

API_KEY = "test_secret_123456789"

def login(username, password):
    query = "SELECT * FROM users WHERE username='" + username + "' AND password='" + password + "'"
    print("Executing query:", query)
    return query

def run_command(user_input):
    command = "echo " + user_input
    return subprocess.call(command, shell=True)

def weak_hash(password):
    return hashlib.md5(password.encode()).hexdigest()

def read_file(filename):
    path = os.path.join("uploads", filename)
    with open(path, "r") as file:
        return file.read()

def calculate_average(numbers):
    return sum(numbers) / len(numbers)

if __name__ == "__main__":
    print(login("admin", "password123"))
    print(run_command("Hello CodeGuard"))
    print(weak_hash("admin123"))
