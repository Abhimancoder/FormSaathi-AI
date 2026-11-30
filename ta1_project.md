# TA1: Bank Transfer Between Objects

## 1. Problem Statement
Create an `Account` class with `account_no` and `balance`. The method `transfer_to(other_account, amount)` moves money safely from one Account object to another. Reject invalid amounts or insufficient funds. Return both balances.

**Required properties:** `account_no`, `balance`  
**Required methods:** `deposit()`, `transfer_to()`

## 2. Class Diagram
```mermaid
classDiagram
    class Account {
        +String account_no
        +float balance
        +__init__(account_no, balance)
        +deposit(amount) float
        +transfer_to(other_account, amount) tuple
    }
```

## 3. Code Implementation
```python
class Account:
    def __init__(self, account_no, balance=0.0):
        self.account_no = account_no
        self.balance = float(balance)
        
    def deposit(self, amount):
        if amount <= 0:
            raise ValueError("Deposit amount must be positive.")
        self.balance += amount
        return self.balance
        
    def transfer_to(self, other_account, amount):
        # Validate that transfer amount is strictly positive
        if amount <= 0:
            raise ValueError("Transfer amount must be positive.")
        
        # Check for sufficient funds
        if amount > self.balance:
            raise ValueError("Insufficient funds for transfer.")
            
        # Deduct from self and deposit into recipient account
        self.balance -= amount
        other_account.deposit(amount)
        
        return self.balance, other_account.balance

if __name__ == "__main__":
    # Setup Accounts
    A = Account("A", 1000)
    B = Account("B", 500)

    # Test Case 1: Transfer 300
    bal_A, bal_B = A.transfer_to(B, 300)
    print(f"A={bal_A:.0f}, B={bal_B:.0f}")

    # Test Case 2: Transfer 1000 from A (current balance is 700)
    try:
        A.transfer_to(B, 1000)
    except ValueError as e:
        print(f"Caught expected error: {e}")

    # Test Case 3: Transfer -10
    try:
        A.transfer_to(B, -10)
    except ValueError as e:
        print(f"Caught expected error: {e}")
```

## 4. Output
```
A=700, B=800
Caught expected error: Insufficient funds for transfer.
Caught expected error: Transfer amount must be positive.
```
