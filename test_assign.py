import requests

API_URL = "http://localhost:8000"
res = requests.post(
    f"{API_URL}/api/admin/assign-plan",
    json={"user_id": "test", "plan_id": "1_week"},
    headers={"Authorization": "Bearer dummy"}
)
print(res.status_code)
print(res.text)
