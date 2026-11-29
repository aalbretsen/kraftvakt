import { mdiRestartAlert } from "@mdi/js";
import { LitElement, css, html, nothing } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import type { Localize } from "../localize";
import "./running-button";
import type { HomeAssistant } from "../types";

/**
 * Tells that a saved configuration is used from the next start of the
 * regulation, with the button that starts it: again while it runs, keeping
 * the appliances and EV chargers as they are.
 */
@customElement("kraftvakt-restart-banner")
export class KraftvaktRestartBanner extends LitElement {
  @property({ attribute: false }) hass!: HomeAssistant;

  @property({ attribute: false }) localize!: Localize;

  @property({ type: Boolean }) narrow = false;

  @property({ type: Boolean }) running = false;

  @state() private error?: string;

  protected render() {
    return html`
      <ha-alert alert-type="warning" .title=${this.localize("restart.title")} .narrow=${this.narrow}>
        <ha-svg-icon slot="icon" .path=${mdiRestartAlert}></ha-svg-icon>
        ${this.localize(this.running ? "restart.text_running" : "restart.text_stopped")} ${this.error ? html`<div class="error">${this.error}</div>` : nothing}
        <kraftvakt-running-button
          slot="action"
          .hass=${this.hass}
          .localize=${this.localize}
          .running=${this.running}
          restart
          @running-error=${(event: CustomEvent<string | undefined>) => (this.error = event.detail)}
        ></kraftvakt-running-button>
      </ha-alert>
    `;
  }

  static styles = css`
    :host {
      display: block;
      margin-bottom: 16px;
    }
    .error {
      margin-top: 8px;
      color: var(--error-color);
    }
  `;
}

declare global {
  interface HTMLElementTagNameMap {
    "kraftvakt-restart-banner": KraftvaktRestartBanner;
  }
}
