# Fault Injection

Part of the [BACpack guide](README.md).

A point's Fault Injection tab plays a list of steps on it: normal, high alarm, low alarm, alarm, fault, or an exact value. Use it to see how your BMS shows and handles a point that misbehaves. The alarms come from the value, the same way they do when the value moves on its own.

## Quick steps

1. Open the point and pick its **Fault Injection** tab.
2. **Add step** for each state, with how many seconds it lasts. A fault step takes a Reliability, a value step takes the value, and an alarm step can take an alarm state number. **Chattering point** fills in a fast on-off pattern.
3. Tick **Loop** to start again at step 1 after the last step. **Start offset** waits before step 1.
4. **Save**, then **Start**. **Stop** ends it and the point goes back to its own value. **Remove sequence** stops it and deletes it.

On a stopped device the tab says "Plays once the device runs".

While a sequence plays, the point's simulator and its feed or connector writes are paused. Binary and Multi-state Outputs can alarm too: their Alarming tab has command failure, which uses Feedback_Value.

To set the same sequence on many points, select them on the device's Objects tab and use **Fault Injection on selected**. It saves and starts the sequence on each one. **Stagger** starts each point a little later than the one before it, evenly or at a random time up to that.

## What the tab warns about

- **This point doesn't fit the steps**: a step asks for something the point can't do, such as a state its type lacks.
- **Priority N holds a value; a step can't take effect under it**: something writes the point at a higher priority than the sequence uses. Relinquish it.
- **Waiting**: the point is out of service, or a proxy point is waiting for its controller to be read.
- **Cleanup pending**: the sequence still owes the controller a write that undoes it. Deleting the point drops that cleanup.

## Sending steps to a real controller

A proxy point (one a BACnet connector maps to a real controller) can run its sequence two ways. **Local only** changes what BACpack shows and leaves the controller alone. **Send to controller** writes each step to the real controller. The tab then warns that it commands the real controller and names its address and point. Don't use it on equipment that is running something. If the controller refuses a write, the tab shows the error and the step it was for.

## What a copy carries

- A JSON config export carries each point's sequence, stopped. Tick **Start running sequences after import** on the Config page to record the ones playing, and the import then asks whether to start them. It says how many send to real controllers.
- A CSV export carries the steps too. A CSV import, a BACnet restore and an import with the box unticked leave sequences stopped.
- Cloning a live controller doesn't copy sequences: it reads the controller, which has none.
- A sequence in a file that no longer fits its point is imported.  Those steps run as normal steps, and the preview lists them.
