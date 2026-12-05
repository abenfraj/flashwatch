// POST /api/e -- the site's visit and download counter. Everything it does is in
// ../lib/event.mjs, which is plain JavaScript and tested without Netlify; this
// file only binds it to the URL and to the site's Blobs store.
import { getStore } from "@netlify/blobs";
import { handle, STORE } from "../lib/event.mjs";

export default (request, context) => handle(request, context, { store: getStore(STORE) });

export const config = { path: "/api/e" };
