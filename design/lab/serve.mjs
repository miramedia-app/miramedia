// node design/lab/serve.mjs [port]   The design lab on 127.0.0.1 (default 8098). No dependencies.
import { start } from './server.mjs';
const { base } = await start(Number(process.argv[2] ?? 8098));
console.log(`Design lab: ${base}/lab/`);
