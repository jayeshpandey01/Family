import * as THREE from "three";

export type MoodName =
  | "neutral"
  | "happy"
  | "warm"
  | "empathetic"
  | "curious"
  | "thoughtful"
  | "sad";

const MOOD_TO_VRM_EXPRESSION: Record<MoodName, string | null> = {
  neutral: null,
  happy: "happy",
  warm: "relaxed",
  empathetic: "relaxed",
  curious: "surprised",
  thoughtful: "neutral",
  sad: "sad",
};

const VRM_MOOD_KEYS = ["happy", "relaxed", "surprised", "sad"] as const;

export interface FacialSink {
  setVrmExpression?: (name: string, weight: number) => void;
  setVrmLookAtTarget?: (target: THREE.Vector3) => void;
  setTalkingHeadMood?: (mood: string) => void;
  setTalkingHeadLookAt?: (target: THREE.Vector3) => void;
}

export class FacialController {
  private activeMood: MoodName = "neutral";
  private targetIntensity = 0;
  private currentWeights: Record<string, number> = {
    happy: 0,
    relaxed: 0,
    surprised: 0,
    sad: 0,
  };
  private lookAtTarget = new THREE.Vector3(0, 1.5, 2.0);
  private readonly expressionDamping = 7.0;

  // Randomized procedural blinking (2.5–5.0s interval, 150ms curve)
  private timeUntilNextBlink = 3.2;
  private blinkElapsed = -1;
  private readonly blinkDurationSec = 0.15;
  private currentBlinkWeight = 0;

  public setExpression(mood: MoodName, intensity = 0.75): void {
    this.activeMood = mood;
    this.targetIntensity = mood === "neutral" ? 0 : Math.max(0, Math.min(1, intensity));
  }

  public setLookAt(target: THREE.Vector3 | [number, number, number]): void {
    if (Array.isArray(target)) {
      this.lookAtTarget.set(target[0], target[1], target[2]);
    } else {
      this.lookAtTarget.copy(target);
    }
  }

  public getActiveMood(): MoodName {
    return this.activeMood;
  }

  public getExpressionWeights(): Record<string, number> {
    return { ...this.currentWeights, blink: this.currentBlinkWeight };
  }

  public getBlinkWeight(): number {
    return this.currentBlinkWeight;
  }

  public update(deltaSec: number, sink?: FacialSink): void {
    const dt = Math.min(Math.max(deltaSec, 0), 0.1);
    const alpha = 1 - Math.exp(-this.expressionDamping * dt);
    const targetKey = MOOD_TO_VRM_EXPRESSION[this.activeMood];

    for (const key of VRM_MOOD_KEYS) {
      const desired = key === targetKey ? this.targetIntensity : 0;
      this.currentWeights[key] += (desired - this.currentWeights[key]) * alpha;
      sink?.setVrmExpression?.(key, this.currentWeights[key]);
    }

    // Procedural blink curve
    if (this.blinkElapsed >= 0) {
      this.blinkElapsed += dt;
      if (this.blinkElapsed >= this.blinkDurationSec) {
        this.blinkElapsed = -1;
        this.currentBlinkWeight = 0;
        this.timeUntilNextBlink = 2.5 + Math.random() * 2.5;
      } else {
        const phase = this.blinkElapsed / this.blinkDurationSec;
        this.currentBlinkWeight = Math.sin(phase * Math.PI);
      }
    } else {
      this.timeUntilNextBlink -= dt;
      if (this.timeUntilNextBlink <= 0) {
        this.blinkElapsed = 0;
        this.currentBlinkWeight = 0;
      }
    }

    sink?.setVrmExpression?.("blink", this.currentBlinkWeight);
    sink?.setVrmLookAtTarget?.(this.lookAtTarget);
    if (sink?.setTalkingHeadMood) {
      const thMood = this.activeMood === "warm" || this.activeMood === "empathetic"
        ? "love"
        : this.activeMood === "curious" || this.activeMood === "thoughtful"
          ? "neutral"
          : this.activeMood;
      sink.setTalkingHeadMood(thMood);
    }
    sink?.setTalkingHeadLookAt?.(this.lookAtTarget);
  }
}
