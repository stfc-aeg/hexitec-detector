/*
 * HexitecReorderPlugin.cpp
 *
 *  Created on: 11 Jul 2018
 *      Author: Christian Angelsen
 */

#include <HexitecReorderPlugin.h>
#include <DebugLevelLogger.h>
#include "version.h"

namespace FrameProcessor
{
  const std::string HexitecReorderPlugin::CONFIG_DROPPED_PACKETS     = "packets_lost";
  const std::string HexitecReorderPlugin::CONFIG_INCOMPLETE_FRAMES   = "incomplete_frames";
  const std::string HexitecReorderPlugin::CONFIG_SENSORS_LAYOUT      = "sensors_layout";
  const std::string HexitecReorderPlugin::CONFIG_FRAMES_PER_TRIGGER  = "frames_per_trigger";
  const std::string HexitecReorderPlugin::CONFIG_STORE_FRAME_TIMESTAMPS = "store_frame_timestamps";

  /**
   * The constructor sets up logging used within the class.
   */
  HexitecReorderPlugin::HexitecReorderPlugin() :
      frames_per_trigger_(3),
      packets_lost_(0),
      incomplete_frames_(0),
      store_frame_timestamps_(false)
  {
    // Setup logging for the class
    logger_ = Logger::getLogger("FP.HexitecReorderPlugin");
    logger_->setLevel(Level::getAll());
    LOG4CXX_TRACE(logger_, "HexitecReorderPlugin version " <<
      this->get_version_long() << " loaded.");
    sensors_layout_str_ = Hexitec::default_sensors_layout_map;
    parse_sensors_layout_map(sensors_layout_str_);
    last_frame_number_ = 100000;
    sec_array_ = rapidjson::kArrayType;
    nano_array_ = rapidjson::kArrayType;
  }

  /**
   * Destructor.
   */
  HexitecReorderPlugin::~HexitecReorderPlugin()
  {
    LOG4CXX_TRACE(logger_, "HexitecReorderPlugin destructor.");
  }

  int HexitecReorderPlugin::get_version_major()
  {
    return ODIN_DATA_VERSION_MAJOR;
  }

  int HexitecReorderPlugin::get_version_minor()
  {
    return ODIN_DATA_VERSION_MINOR;
  }

  int HexitecReorderPlugin::get_version_patch()
  {
    return ODIN_DATA_VERSION_PATCH;
  }

  std::string HexitecReorderPlugin::get_version_short()
  {
    return ODIN_DATA_VERSION_STR_SHORT;
  }

  std::string HexitecReorderPlugin::get_version_long()
  {
    return ODIN_DATA_VERSION_STR;
  }

  /**
   * Configure the Hexitec plugin.  This receives an IpcMessage which should be processed
   * to configure the plugin, and any response can be added to the reply IpcMessage. This
   * plugin supports the following configuration parameters:
   * 
   * - sensors_layout_str_  <=> sensors_layout
   * - packets_lost_        <=> packets_lost
   * - incomplete_frames_   <=> incomplete_frames
   * - frames_per_trigger_  <=> frames_per_trigger
   *
   * \param[in] config - Reference to the configuration IpcMessage object.
   * \param[in] reply - Reference to the reply IpcMessage object.
   */
  void HexitecReorderPlugin::configure(OdinData::IpcMessage& config, OdinData::IpcMessage& reply)
  {
    if (config.has_param(HexitecReorderPlugin::CONFIG_SENSORS_LAYOUT))
    {
      sensors_layout_str_ =
        config.get_param<std::string>(HexitecReorderPlugin::CONFIG_SENSORS_LAYOUT);
      parse_sensors_layout_map(sensors_layout_str_);
    }

    if (config.has_param(HexitecReorderPlugin::CONFIG_DROPPED_PACKETS))
    {
      packets_lost_ = config.get_param<unsigned int>(HexitecReorderPlugin::CONFIG_DROPPED_PACKETS);
    }

    if (config.has_param(HexitecReorderPlugin::CONFIG_INCOMPLETE_FRAMES))
    {
      incomplete_frames_ =
        config.get_param<unsigned int>(HexitecReorderPlugin::CONFIG_INCOMPLETE_FRAMES);
    }

    if (config.has_param(HexitecReorderPlugin::CONFIG_FRAMES_PER_TRIGGER))
    {
      frames_per_trigger_ = config.get_param<int>(HexitecReorderPlugin::CONFIG_FRAMES_PER_TRIGGER);
      LOG4CXX_DEBUG_LEVEL(2, logger_, "Frames per trigger set to " << frames_per_trigger_);
    }

    if (config.has_param(HexitecReorderPlugin::CONFIG_STORE_FRAME_TIMESTAMPS))
    {
      store_frame_timestamps_ = config.get_param<bool>(HexitecReorderPlugin::CONFIG_STORE_FRAME_TIMESTAMPS);
      LOG4CXX_DEBUG_LEVEL(2, logger_, "Store frame timestamp set to " << store_frame_timestamps_);
    }

  }

  void HexitecReorderPlugin::requestConfiguration(OdinData::IpcMessage& reply)
  {
  	// Return the configuration of the reorder plugin
  	std::string base_str = get_name() + "/";
    reply.set_param(base_str + HexitecReorderPlugin::CONFIG_SENSORS_LAYOUT, sensors_layout_str_);
    reply.set_param(base_str + HexitecReorderPlugin::CONFIG_DROPPED_PACKETS, packets_lost_);
    reply.set_param(base_str + HexitecReorderPlugin::CONFIG_INCOMPLETE_FRAMES, incomplete_frames_);
    reply.set_param(base_str + HexitecReorderPlugin::CONFIG_FRAMES_PER_TRIGGER, frames_per_trigger_);
    reply.set_param(base_str + HexitecReorderPlugin::CONFIG_STORE_FRAME_TIMESTAMPS, store_frame_timestamps_);
  }

  /**
   * Collate status information for the plugin.  The status is added to the status IpcMessage object.
   *
   * \param[in] status - Reference to an IpcMessage value to store the status.
   */
  void HexitecReorderPlugin::status(OdinData::IpcMessage& status)
  {
    // Record the plugin's status items
    LOG4CXX_DEBUG_LEVEL(3, logger_, "Status requested for HexitecReorderPlugin");
    status.set_param(get_name() + "/sensors_layout", sensors_layout_str_);
    status.set_param(get_name() + "/packets_lost", packets_lost_);
    status.set_param(get_name() + "/incomplete_frames", incomplete_frames_);
    status.set_param(get_name() + "/frames_per_trigger", frames_per_trigger_);
    if (store_frame_timestamps_)
    {
      status.set_param(get_name() + "/nsec_array", nano_array_);
      status.set_param(get_name() + "/sec_array", sec_array_);
    }
  }

  /**
   * Reset process plugin statistics, i.e. counters of packets lost and incomplete frames
   */
  bool HexitecReorderPlugin::reset_statistics()
  {
    LOG4CXX_DEBUG_LEVEL(1, logger_, "Statistics reset requested for Reorder plugin")
    // Reset packets lost and incomplete frames counters
    packets_lost_ = 0;
    incomplete_frames_ = 0;
    return true;
  }

  /** Process an EndOfAcquisition Frame.
  *
  * Prepare for next acquisition on receiving end of acquisition
  */
  void HexitecReorderPlugin::process_end_of_acquisition()
  {
    ;
  }

  /**
   * Process and report lost UDP packets for the frame
   *
   * \param[in] frame - Pointer to a Frame object.
   */
  void HexitecReorderPlugin::process_lost_packets(boost::shared_ptr<Frame>& frame)
  {
    const Hexitec::FrameHeader* hdr_ptr =
      static_cast<const Hexitec::FrameHeader*>(frame->get_data_ptr());
    Hexitec::SensorConfigNumber sensors_config =
      static_cast<Hexitec::SensorConfigNumber>(sensors_config_);
    if (hdr_ptr->total_packets_received < Hexitec::num_fem_frame_packets(sensors_config)){
      int packets_lost =
        Hexitec::num_fem_frame_packets(sensors_config) - hdr_ptr->total_packets_received;
      LOG4CXX_ERROR(logger_, "Frame number " << hdr_ptr->frame_number << " has dropped " <<
        packets_lost << " packet(s)");
      packets_lost_ += packets_lost;
      incomplete_frames_++;
      LOG4CXX_ERROR(logger_, "Total packets lost since startup " << packets_lost_
        << ", in " << incomplete_frames_ << " incomplete frame(s)");
    }
  }

  /**
   * Perform processing on the frame.
   *
   * \param[in] frame - Pointer to a Frame object.
   */
  void HexitecReorderPlugin::process_frame(boost::shared_ptr<Frame> frame)
  {
    LOG4CXX_DEBUG_LEVEL(3, logger_, "Received a new frame...");
    Hexitec::FrameHeader* hdr_ptr = static_cast<Hexitec::FrameHeader*>(frame->get_data_ptr());
    this->process_lost_packets(frame);

    frame->set_frame_number(hdr_ptr->frame_number);

    LOG4CXX_DEBUG_LEVEL(3, logger_, "Raw frame number: " << hdr_ptr->frame_number);

    LOG4CXX_DEBUG_LEVEL(3, logger_, "First packet of frame: " << hdr_ptr->frame_number
      << " arrived at Secs: " << hdr_ptr->frame_start_time.tv_sec
      << ", Nanosecs: " << hdr_ptr->frame_start_time.tv_nsec);

    if (store_frame_timestamps_)
    {

      // Start of new acquisition if this frame number < last frame number
      // BUT occasionally the odd frame arrives out of sequence when 5 frames/trigger
      // i.e. frames sequence: 50, 51, 53, 52, 54
      if (frame->get_frame_number() < (last_frame_number_ - 2))
      {
        LOG4CXX_DEBUG_LEVEL(1, logger_, "Start of acquisition detected.");
        sec_array_.Clear();
        nano_array_.Clear();
      }

      last_frame_number_ = frame->get_frame_number();
      if (frame->get_frame_number() % frames_per_trigger_ == 0)
      {
        sec_array_.PushBack(hdr_ptr->frame_start_time.tv_sec, sec_allocator_);
        nano_array_.PushBack(hdr_ptr->frame_start_time.tv_nsec, nano_allocator_);
      }
    }

    // Determine the size of the output reordered image
    const std::size_t output_image_size = reordered_image_size();

    // Obtain a pointer to the start of the data in the frame
    const void* data_ptr = static_cast<const void*>(
      static_cast<const char*>(frame->get_data_ptr()) + sizeof(Hexitec::FrameHeader)
    );

    // Define pointer to the input image data
    void* input_ptr = static_cast<void *>(
      static_cast<char *>(const_cast<void *>(data_ptr)));

    try
    {
      FrameMetaData processed_meta;

      // Frame meta data common to both datasets
      dimensions_t dims(2);
      dims[0] = image_height_;
      dims[1] = image_width_;
      processed_meta.set_dimensions(dims);
      processed_meta.set_compression_type(no_compression);
      processed_meta.set_data_type(raw_float);
      processed_meta.set_frame_number(hdr_ptr->frame_number);

      // For processed_frames dataset, reuse existing meta data as only dataset name, data type will differ

      // Set the dataset name
      processed_meta.set_dataset_name("processed_frames");

      boost::shared_ptr<Frame> data_frame;
      data_frame = boost::shared_ptr<Frame>(new DataBlockFrame(processed_meta, output_image_size));

      // Get a pointer to the data buffer in the output frame
      void* output_ptr = data_frame->get_data_ptr();

      // Turn unsigned short raw pixel data into float data type
      convert_pixels_without_reordering(static_cast<unsigned short *>(input_ptr),
        static_cast<float *>(output_ptr));

      const std::string& dataset = processed_meta.get_dataset_name();
      LOG4CXX_DEBUG_LEVEL(3, logger_, "Pushing " << dataset << " dataset, frame number: " <<
        data_frame->get_frame_number());
      this->push(data_frame);

      // Construct raw data frame

      FrameMetaData raw_meta;

      // Frame meta data common to both datasets
      raw_meta.set_dimensions(dims);
      raw_meta.set_compression_type(no_compression);
      raw_meta.set_data_type(raw_16bit);
      raw_meta.set_frame_number(hdr_ptr->frame_number);
      const std::size_t raw_image_size = image_width_ * image_height_ * sizeof(unsigned short);
      // Set the dataset name
      raw_meta.set_dataset_name("raw_frames");

      boost::shared_ptr<Frame> raw_frame;
      raw_frame =
        boost::shared_ptr<Frame>(new DataBlockFrame(raw_meta, raw_image_size));

      // Get a pointer to the data buffer in the output frame
      output_ptr = raw_frame->get_data_ptr();

      // Turn unsigned short raw pixel data into unsigned short frame
      memcpy(static_cast<unsigned short *>(output_ptr), static_cast<unsigned short *>(input_ptr),
        image_pixels_ * sizeof(short));

      LOG4CXX_DEBUG_LEVEL(3, logger_, "Pushing raw_frames dataset, frame number: " <<
        raw_frame->get_frame_number());
      this->push(raw_frame);

    }
    catch (const std::exception& e)
    {
      LOG4CXX_ERROR(logger_, "HexitecReorderPlugin failed: " << e.what());
    }
  }

  /**
   * Determine the size of a reordered image.
   *
   * \return size of the reordered image in bytes
   */
  std::size_t HexitecReorderPlugin::reordered_image_size()
  {
    return image_width_ * image_height_ * sizeof(float);
  }

  /**
   * Convert an image's pixels from unsigned short to float data type, do not reorder.
   *
   * \param[in] in - Pointer to the incoming image data.
   * \param[in] out - Pointer to the allocated memory where the converted image is written.
   *
   */
  void HexitecReorderPlugin::convert_pixels_without_reordering(unsigned short *in, float *out)
  {
    for (int i=0; i<image_pixels_; i++)
    {
      // Do not reorder pixels:
      out[i] = (float)in[i];
    }
  }

  /** Parse the number of sensors map configuration string.
   * 
   * This method parses a configuration string containing number of sensors mapping information,
   * which is expected to be of the format "NxN" e.g, 2x2. The map is saved in a member variable.
   * 
   * \param[in] sensors_layout_str - string of number of sensors configured
   * \return number of valid map entries parsed from string
   */
  std::size_t HexitecReorderPlugin::parse_sensors_layout_map(const std::string sensors_layout_str)
  {
    // Clear the current map
    sensors_layout_.clear();

    // Define entry and port:idx delimiters
    const std::string entry_delimiter("x");

    // Vector to hold entries split from map
    std::vector<std::string> map_entries;

    // Split into entries
    boost::split(map_entries, sensors_layout_str, boost::is_any_of(entry_delimiter));

    // If a valid entry is found, save into the map
    if (map_entries.size() == 2) {
      int sensor_rows = static_cast<int>(strtol(map_entries[0].c_str(), NULL, 10));
      int sensor_columns = static_cast<int>(strtol(map_entries[1].c_str(), NULL, 10));
      sensors_layout_[0] = Hexitec::HexitecSensorLayoutMapEntry(sensor_rows, sensor_columns);
      // Successfully parsed, update sensors_config too
      set_sensors_config(sensors_layout_[0].sensor_rows_, sensors_layout_[0].sensor_columns_);
    }

    image_width_  = sensors_layout_[0].sensor_columns_ * Hexitec::pixel_columns_per_sensor;
    image_height_ = sensors_layout_[0].sensor_rows_ * Hexitec::pixel_rows_per_sensor;
    image_pixels_ = image_width_ * image_height_;

    // Return the number of valid entries parsed
    return sensors_layout_.size();
  }

  /** Match the number of sensors to a corresponding SensorConfigNumber.
   * 
   * This method compares the number of sensors against the known detector configurations.
   * Assuming it's a valid selection, the matching Hexitec::SensorConfigNumber value is
   * assigned to the sensors_config_ member variable.
   * 
   * \param[in] sensor_rows - number of sensors in the vertical plane
   * \param[in] sensor_columns - number of sensors in the horizontal plane
   * \return whether elections matches a known configuration
   */
  bool HexitecReorderPlugin::set_sensors_config(int sensor_rows, int sensor_columns)
  {
    bool parseOK = false;
    if ((sensor_rows == 1) && (sensor_columns == 1))
    {
      // Single sensor, i.e. 1x1
      sensors_config_ = Hexitec::sensorConfigOne;
      parseOK = true;
    }
    if (sensor_rows == 2)
    {
      if (sensor_columns == 2)
      {
        // 2x2
        sensors_config_ = Hexitec::sensorConfigTwo;
        parseOK = true;
      }
      else if (sensor_columns == 6)
      {
        // 2x6
        sensors_config_ = Hexitec::sensorConfigThree;
        parseOK = true;
      }
    }
    return parseOK;
  }

} /* namespace FrameProcessor */

