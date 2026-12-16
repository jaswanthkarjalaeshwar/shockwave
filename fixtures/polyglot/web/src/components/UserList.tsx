import { useState } from "react";
import { listUsers, type UserSummary } from "@/api/client";

export function UserList() {
  const [users, setUsers] = useState<UserSummary[]>([]);
  // listUsers is the only data source for this component.
  listUsers(20).then(setUsers);
  return users.length;
}
