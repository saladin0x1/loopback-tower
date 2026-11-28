package android.os;
import java.io.FileDescriptor;
// Compile-time shim for android.os.Binder: adds @hide markVintfStability().
// Device runtime uses the real Binder; this is bootclasspath-prefix only.
public class Binder implements IBinder {
  public Binder() {}
  public Binder(String descriptor) {}
  public void attachInterface(IInterface owner, String descriptor) {}
  public void markVintfStability() {}                 // @hide on device
  public String getInterfaceDescriptor() { return null; }
  public boolean pingBinder() { return true; }
  public boolean isBinderAlive() { return true; }
  public IInterface queryLocalInterface(String descriptor) { return null; }
  public void dump(FileDescriptor fd, String[] args) {}
  public void dumpAsync(FileDescriptor fd, String[] args) {}
  public boolean transact(int code, Parcel data, Parcel reply, int flags) throws RemoteException { return false; }
  protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException { return false; }
  public void linkToDeath(IBinder.DeathRecipient recipient, int flags) {}
  public boolean unlinkToDeath(IBinder.DeathRecipient recipient, int flags) { return true; }
  public IBinder asBinder() { return this; }
}
