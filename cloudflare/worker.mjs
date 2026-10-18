import { DurableObject } from 'cloudflare:workers';
import { OrreryController, handleWorkerRequest } from './controller.mjs';

export class OrreryContainer extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.controller = new OrreryController(ctx, env);
    ctx.blockConcurrencyWhile(() => this.controller.initialize());
  }

  fetch(request) { return this.controller.fetch(request); }
  alarm() { return this.controller.alarm(); }
}

export default { fetch: handleWorkerRequest };
