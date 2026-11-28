package android.os;
// Compile-time shim: public android.jar lacks the @hide vintf-stability members.
// At runtime the device's real android.os.Parcelable provides these.
public interface Parcelable {
  int CONTENTS_FILE_DESCRIPTOR = 1;
  int PARCELABLE_WRITE_RETURN_VALUE = 1;
  int PARCELABLE_STABILITY_LOCAL = 0;   // @hide on device
  int PARCELABLE_STABILITY_VINTF = 1;   // @hide on device
  int describeContents();
  void writeToParcel(Parcel dest, int flags);
  default int getStability() { return PARCELABLE_STABILITY_LOCAL; } // @hide on device
  interface Creator<T> {
    T createFromParcel(Parcel source);
    T[] newArray(int size);
  }
  interface ClassLoaderCreator<T> extends Creator<T> {
    T createFromParcel(Parcel source, ClassLoader loader);
  }
}
