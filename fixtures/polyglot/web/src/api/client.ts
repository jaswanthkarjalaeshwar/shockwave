export interface UserSummary {
  id: number;
  name: string;
}

export async function listUsers(limit: number): Promise<UserSummary[]> {
  const res = await fetch(`/api/users?limit=${limit}`);
  return res.json();
}

export async function createUser(name: string, email: string) {
  const res = await fetch("/api/users", { method: "POST", body: JSON.stringify({ name, email }) });
  return res.json();
}
