#define BOOST_TEST_MODULE "HexitecFrameProcessorTests"
#define BOOST_TEST_MAIN
#include <boost/test/unit_test.hpp>
#include <boost/shared_ptr.hpp>

#include <cstring>
#include <iostream>

#include "HexitecReorderPlugin.h"
#include "DataBlockFrame.h"
#include "IpcMessage.h"

class HexitecReorderPluginTestFixture
{
public:
	HexitecReorderPluginTestFixture() :
		sensors_config(Hexitec::sensorConfigThree),
		full_packets(Hexitec::num_fem_frame_packets(sensors_config))
	{
		plugin.set_name("reorder");
		OdinData::IpcMessage config;
		OdinData::IpcMessage reply;
		config.set_param("sensors_layout", std::string("2x6"));
		plugin.configure(config, reply);
	}

	~HexitecReorderPluginTestFixture()
	{
	}

	/** Build a raw 2x6 frame whose header records packets_received packets. */
	boost::shared_ptr<FrameProcessor::Frame> make_frame(uint32_t frame_number, uint32_t packets_received)
	{
		FrameProcessor::FrameMetaData meta;
		meta.set_frame_number(frame_number);
		boost::shared_ptr<FrameProcessor::Frame> frame(
			new FrameProcessor::DataBlockFrame(meta, Hexitec::max_frame_size(sensors_config)));
		std::memset(frame->get_data_ptr(), 0, Hexitec::max_frame_size(sensors_config));
		Hexitec::FrameHeader* hdr = static_cast<Hexitec::FrameHeader*>(frame->get_data_ptr());
		hdr->frame_number = frame_number;
		hdr->total_packets_received = packets_received;
		return frame;
	}

	/** Pass a frame to the plugin, as the upstream plugin or frame receiver would. */
	void process(boost::shared_ptr<FrameProcessor::Frame> frame)
	{
		static_cast<FrameProcessor::IFrameCallback&>(plugin).callback(frame);
	}

	unsigned int status_value(const std::string& item)
	{
		OdinData::IpcMessage status;
		plugin.status(status);
		return status.get_param<unsigned int>("reorder/" + item);
	}

	FrameProcessor::HexitecReorderPlugin plugin;
	Hexitec::SensorConfigNumber sensors_config;
	uint32_t full_packets;
};

BOOST_FIXTURE_TEST_SUITE(HexitecReorderPluginUnitTest, HexitecReorderPluginTestFixture);

BOOST_AUTO_TEST_CASE(CompleteFramesAreNotCountedIncomplete)
{
	process(make_frame(0, full_packets));
	process(make_frame(1, full_packets));
	BOOST_CHECK_EQUAL(status_value("incomplete_frames"), 0);
	BOOST_CHECK_EQUAL(status_value("packets_lost"), 0);
}

BOOST_AUTO_TEST_CASE(IncompleteFramesAreCounted)
{
	process(make_frame(0, full_packets));
	process(make_frame(1, full_packets - 3));
	process(make_frame(2, full_packets));
	process(make_frame(3, full_packets - 1));
	BOOST_CHECK_EQUAL(status_value("incomplete_frames"), 2);
	BOOST_CHECK_EQUAL(status_value("packets_lost"), 4);
}

BOOST_AUTO_TEST_CASE(IncompleteFramesReportedInConfiguration)
{
	process(make_frame(0, full_packets - 2));
	OdinData::IpcMessage reply;
	plugin.requestConfiguration(reply);
	BOOST_CHECK_EQUAL(reply.get_param<unsigned int>("reorder/incomplete_frames"), 1);
}

BOOST_AUTO_TEST_CASE(ResetStatisticsClearsIncompleteFrames)
{
	process(make_frame(0, full_packets - 2));
	BOOST_CHECK_EQUAL(status_value("incomplete_frames"), 1);
	BOOST_CHECK(plugin.reset_statistics());
	BOOST_CHECK_EQUAL(status_value("incomplete_frames"), 0);
	BOOST_CHECK_EQUAL(status_value("packets_lost"), 0);
}

BOOST_AUTO_TEST_CASE(ConfigureClearsIncompleteFrames)
{
	process(make_frame(0, full_packets - 2));
	OdinData::IpcMessage config;
	OdinData::IpcMessage reply;
	config.set_param("incomplete_frames", 0);
	plugin.configure(config, reply);
	BOOST_CHECK_EQUAL(status_value("incomplete_frames"), 0);
}

BOOST_AUTO_TEST_SUITE_END();
