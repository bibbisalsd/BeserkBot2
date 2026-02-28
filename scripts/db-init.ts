import { initDbSchema } from "../src/lib/db";

async function main() {
  await initDbSchema();
  console.log("Database schema initialized.");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
