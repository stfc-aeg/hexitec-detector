"""Adapter for ODIN control archiver

This class implements an adapter used for archiving Odin-data HDF5 files

Christian Angelsen, STFC Application Engineering
"""
import logging
import time
from persistqueue import Queue
from concurrent import futures
from datetime import datetime
from datetime import timezone
import numpy as np
import subprocess
import h5py
import glob
import os
import re
import selectors
import tempfile

from threading import Thread
from tornado.escape import json_decode

from odin.adapters.adapter import ApiAdapter, ApiAdapterResponse, request_types, response_types
from odin.adapters.parameter_tree import ParameterTree, ParameterTreeError
from odin._version import __version__


class ArchiverAdapter(ApiAdapter):
    """Archiver adapter class for the ODIN server.

    This adapter provides the functionality to archive data files from
    remote PCs into a local directory.
    """

    def __init__(self, **kwargs):
        """Initialize the ArchiverAdapter object.

        This constructor initializes the ArchiverAdapter object.

        :param kwargs: keyword arguments specifying options
        """
        # Intialise superclass
        super(ArchiverAdapter, self).__init__(**kwargs)

        self.archiver = Archiver(self.options)

        logging.debug('ArchiverAdapter loaded')

    @response_types('application/json', default='application/json')
    def get(self, path, request):
        """Handle an HTTP GET request.

        This method handles an HTTP GET request, returning a JSON response.

        :param path: URI path of request
        :param request: HTTP request object
        :return: an ApiAdapterResponse object containing the appropriate response
        """
        try:
            response = self.archiver.get(path)
            status_code = 200
        except ParameterTreeError as e:
            response = {'error': str(e)}
            status_code = 400

        content_type = 'application/json'

        return ApiAdapterResponse(response, content_type=content_type,
                                  status_code=status_code)

    @request_types('application/json')
    @response_types('application/json', default='application/json')
    def put(self, path, request):
        """Handle an HTTP PUT request.

        This method handles an HTTP PUT request, returning a JSON response.

        :param path: URI path of request
        :param request: HTTP request object
        :return: an ApiAdapterResponse object containing the appropriate response
        """

        content_type = 'application/json'

        try:
            data = json_decode(request.body)
            self.archiver.set(path, data)
            response = self.archiver.get(path)
            status_code = 200
        except ArchiverError as e:
            response = {'error': str(e)}
            status_code = 400
        except (TypeError, ValueError) as e:
            response = {'error': 'Failed to decode PUT request body: {}'.format(str(e))}
            status_code = 400

        logging.debug(response)

        return ApiAdapterResponse(response, content_type=content_type,
                                  status_code=status_code)

    def delete(self, path, request):
        """Handle an HTTP DELETE request.

        This method handles an HTTP DELETE request, returning a JSON response.

        :param path: URI path of request
        :param request: HTTP request object
        :return: an ApiAdapterResponse object containing the appropriate response
        """
        response = 'ArchiverAdapter: DELETE on path {}'.format(path)
        status_code = 200

        logging.debug(response)

        return ApiAdapterResponse(response, status_code=status_code)

    def cleanup(self):
        """Clean up adapter state at shutdown.

        This method cleans up the adapter state when called by the server at e.g. shutdown.
        It simplied calls the cleanup function of the archiver instance.
        """
        self.archiver.cleanup()


class ArchiverError(Exception):
    """Simple exception class to wrap lower-level exceptions."""

    pass


class Archiver():
    """Archiver - class that archives data files from remote servers to local directory."""

    # Thread executor used for background tasks
    executor = futures.ThreadPoolExecutor(max_workers=1)

    # Pause (s) after an unexpected error in the worker thread, so a persistent fault doesn't spin
    WORKER_ERROR_PAUSE = 1.0

    # Retry delays (s) while the destination can't take files: doubling from first to max
    DESTINATION_RETRY_FIRST = 5.0
    DESTINATION_RETRY_MAX = 60.0
    # Bytes written (and synced) to test the destination, so a full disk fails the test too
    DESTINATION_PROBE_BYTES = 65536
    # rsync receiver errors meaning the destination as a whole is out of space
    DESTINATION_FULL_ERRORS = ("No space left on device", "Disk quota exceeded")

    def __init__(self, options):
        """Initialise the Archiver object.

        This constructor initlialises the Archiver object, building a parameter tree and
        resumes archiving data file(s) if previously interrupted
        """
        # Parse options
        self.local_dir = options.get('local_dir', "/")
        # The persistent queue's files go in their own directory if one is configured, so a
        # problem with the destination (local_dir) doesn't also stop files being queued
        self.queue_dir = options.get('queue_dir', self.local_dir)
        self.bandwidth_limit = options.get('bandwidth_limit', None)
        self.remove_source_files = bool(options.get('remove_source_files', None))
        logging.debug(f"Configuration: local_dir={self.local_dir}, bandwidth_limit={self.bandwidth_limit}")
        logging.debug(f"Configuration: queue_dir={self.queue_dir}")
        logging.debug(f"Configuration: remove_source_files={self.remove_source_files}")

        # Store initialisation time
        self.init_time = time.time()

        # Get package version information
        version_info = __version__

        self.number_files_archived = 0
        self.number_files_failed = 0

        # Track history of errors, messages
        self.errors_history = []
        timestamp = self.create_timestamp()
        self.last_message_timestamp = ''
        self.log_messages = []
        self.log_messages.append([timestamp, "initialised OK"])
        # File transfer information
        self.status = "Initialised"
        self.filename_transferring = ""
        self.transfer_progress = ""
        self.archiving_in_progress = False
        # Why the destination can't take files ("" when it can), and the next retry delay
        self.destination_problem = ""
        self.retry_delay = self.DESTINATION_RETRY_FIRST
        # Persistent Queue
        self.queue = Queue(self.queue_dir)
        self.qsize = self.queue.qsize

        # Store all information in a parameter tree
        self.param_tree = ParameterTree({
            'bandwidth_limit': (lambda: self.bandwidth_limit, None),
            'destination_problem': (lambda: self.destination_problem, None),
            'errors_history': (lambda: self.errors_history, None),
            'filename_transferring': (lambda: self.filename_transferring, None),
            'files_to_archive': (None, self.set_files_to_archive),
            'last_message_timestamp': (lambda: self.last_message_timestamp, self.get_log_messages),
            'local_dir': (lambda: self.local_dir, self.set_local_dir),
            'log_messages': (lambda: self.log_messages, None),
            'queue_dir': (lambda: self.queue_dir, None),
            'odin_version': version_info,
            'remove_source_files': (lambda: self.remove_source_files, None),
            'server_uptime': (self.get_server_uptime, None),
            'transfer_progress': (lambda: self.transfer_progress, None),
            'files_archived': (lambda: self.number_files_archived, None),
            'transfers_failed': (lambda: self.number_files_failed, None),
            'status': (lambda: self.status, None),
            'queue_length': (self.queue.qsize, None)
        })

        self.proc = None
        self.background_task_enable = True
        self.start_background_tasks()

    def start_background_tasks(self):
        """Start the background worker thread."""
        logging.debug("Launching worker thread")

        self.background_task_enable = True

        # Implementation using threading.Thread class
        self.background_task = Thread(target=self.background_worker, args=(None,))
        self.background_task.start()

    def stop_background_tasks(self):
        """Stop the background tasks."""
        self.background_task_enable = False
        if self.proc is not None:
            self.proc.kill()
        else:
            logging.debug("Worker thread idle")

    def background_worker(self, msg=None):
        """Run the adapter worker thread.

        This simply wait until the queue has any file(s) to transfer. It will shutdown gracefully
        when the cleanup function boggles the background_task_enable to False.
        """
        # This is the worker running in its own thread
        while self.background_task_enable:
            if self.queue.qsize() == 0:
                time.sleep(0.1)
            else:
                # logging.debug(f"DEBUG: File(s) in Q = ({self.queue.qsize()})")
                try:
                    self.archive_files()
                except Exception as e:
                    # Keep the thread alive: if it exits, nothing drains the queue until the
                    # archiver is restarted
                    self.flag_error("Archiving failed unexpectedly, carrying on", e)
                    self.archiving_in_progress = False
                    self.status = "Error"
                    time.sleep(self.WORKER_ERROR_PAUSE)
        self.status = "Halted"

    def archive_files(self, msg=None):
        """Execute archiving of files onto local dir."""
        self.archiving_in_progress = True
        logging.debug("Transferring file(s)..")
        local_dir = self.local_dir
        files_failed_this_time = 0
        files_archived_this_time = 0
        options = '-aP'
        resume = '--append'
        while self.background_task_enable and not self.queue.empty():
            # Leave the queue untouched while the destination can't take files
            problem = self.check_destination()
            if problem:
                if not self.wait_for_destination(problem):
                    break
                continue
            full_path = self.queue.get()
            try:
                server, file = full_path.split(":")
            except (ValueError, AttributeError):
                self.flag_error(f"Unexpected Queue item: {full_path}")
                self._task_done()
                continue

            if self.is_server_accessible(server):
                self.flag_error(f"Node {server} unreachable, skipped file {file}")
                files_failed_this_time += 1
                self.number_files_failed += 1
                self._task_done()
                continue

            r_cmd = ['rsync', options, resume, f'{server}:{file}', local_dir]
            if self.bandwidth_limit:
                bwlimit = f"--bwlimit={self.bandwidth_limit}"
                r_cmd.append(bwlimit)
            # logging.debug(f"DEBUG: Built rsync r_cmd: {r_cmd}. ")
            result = self.transfer_file(full_path, r_cmd)
            if result is None:
                # Shutting down; the file is back in the queue
                self.archiving_in_progress = False
                return
            bOK, errors = result
            if bOK:
                self.destination_recovered()
                self.flag_ok(f"Copied {server}:{file} to {local_dir}")
                files_archived_this_time += 1
                self.number_files_archived += 1
                # File transferred, check whether all data of same acquisition received:
                if self.check_run_data_completed(file):
                    if self.map_virtual_datasets(file) != 0:
                        logging.warning("VDS failed to map the virtual datasets")
            else:
                self.flag_error(f"Failed to copy {server}:{file} error: {errors}")
                files_failed_this_time += 1
                self.number_files_failed += 1
            # Once rsync transfer completed, persist the change in the queue (item dequeued):
            self._task_done()
        logging.debug(f"Archiving completed, {files_archived_this_time} file(s) archived.")
        if files_failed_this_time:
            logging.warning(f"Couldn't archive {files_failed_this_time} file(s).")
        self.archiving_in_progress = False
        self.status = "Idle"

    def transfer_file(self, full_path, r_cmd):
        """Run rsync for one queued file, retrying while the destination can't take files.

        Returns (bOK, errors), or None if the archiver is shutting down, in which case the file
        has been put back in the queue.
        """
        while True:
            logging.debug(f"Transferring {full_path}")
            bOK, errors, rc = self.execute_rsync_command(r_cmd)
            # logging.debug(f" DEBUG rsync completed; bOK: {bOK} errors: {errors} rc: {rc}")
            # Was rsync killed by stop_background_tasks()? Decided by the flag rather than
            # rsync's return code: code 255 also means an ssh failure, which used to halt the
            # worker for good
            if not bOK and not self.background_task_enable:
                # Put current entry back into the queue to prevent partial transfer
                self.queue.put(full_path)
                return None
            problem = "" if bOK else self.destination_failure(errors)
            if not problem:
                return bOK, errors
            # The destination can't take files: hold on to this one and retry it, rather than
            # dropping it or moving it behind later files (the run's meta file must still
            # arrive after its data files)
            if not self.wait_for_destination(problem):
                self.queue.put(full_path)
                return None

    def check_destination(self):
        """Return why local_dir can't take files, or "" if it can.

        Writes and syncs a small temporary file, so an unwritable or missing directory, a
        read-only filesystem and a full disk are all caught.
        """
        try:
            with tempfile.TemporaryFile(dir=self.local_dir) as probe:
                probe.write(bytes(self.DESTINATION_PROBE_BYTES))
                probe.flush()
                os.fsync(probe.fileno())
        except OSError as e:
            return str(e)
        return ""

    def destination_failure(self, errors):
        """Return why a failed transfer is the destination's fault, or "" if it isn't.

        Only these failures are retried. Anything else (source file missing, ssh failure, a
        problem with one file at the destination) fails that file, as before, so it can't block
        the queue.
        """
        problem = self.check_destination()
        if problem:
            return problem
        for line in errors:
            if "[receiver]" in line and any(e in line for e in self.DESTINATION_FULL_ERRORS):
                return line
        return ""

    def wait_for_destination(self, problem):
        """Record that the destination can't take files, then wait before retrying.

        Reports the problem once per outage. Returns False if the archiver is shutting down.
        """
        if not self.destination_problem:
            self.flag_error(f"Can't write to {self.local_dir} ({problem}); holding the queue "
                            "and retrying until it's fixed")
        self.destination_problem = problem
        delay = self.retry_delay
        self.retry_delay = min(delay * 2, self.DESTINATION_RETRY_MAX)
        self.status = f"Waiting for {self.local_dir} to be writable, retrying in {delay:g} s"
        return self._sleep_unless_stopped(delay)

    def destination_recovered(self):
        """Note that a transfer succeeded, ending any destination outage."""
        if self.destination_problem:
            self.flag_ok(f"{self.local_dir} is writable again, resuming transfers")
            self.destination_problem = ""
        self.retry_delay = self.DESTINATION_RETRY_FIRST

    def _sleep_unless_stopped(self, seconds):
        """Sleep, waking early if the archiver shuts down. Returns False if it is."""
        deadline = time.monotonic() + seconds
        while self.background_task_enable:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 0.1))
        return self.background_task_enable

    def _task_done(self):
        """Mark the current queue item done, tolerating persistqueue's task count being short.

        persistqueue counts unfinished items separately from the queue size. If put() failed
        while saving the queue state, the item is queued but not counted (see
        set_files_to_archive), and task_done() raises ValueError for it. Uncaught, that ended
        the worker thread.
        """
        try:
            self.queue.task_done()
        except ValueError as e:
            logging.warning(f"Queue task count out of step ({e}), carrying on")

    def is_server_accessible(self, server):
        """Ping server to determine if it exists.

        Returns 0 if successful, 1 if unreachable.
        """
        cmd = ['ping', server, '-c', '1', '-W', '2']
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.wait()
        return p.poll()

    def parse_rsync_output(self, bytes_object):
        """Parse output from rsync command execution.

        Typically output look like this:
        sending incremental file list
        08-11-002_000000.h5
                32,768   0%    0.00kB/s    0:00:00
            108,592,900  44%  103.35MB/s    0:00:01
            246,080,238 100%  112.76MB/s    0:00:02 (xfr#1, to-chk=0/1)
        """
        bytes_stripped = bytes_object.strip()
        string_object = bytes_stripped.decode("utf-8")
        if string_object.endswith(".h5"):
            self.filename_transferring = string_object
            self.status = "Transferring file.."
            return
        # Check string contains '%' otherwise no transfer data in string
        if "%" not in string_object:
            return
        if "chk" in string_object:
            self.status = "File transferred"
            self.transfer_progress = 100
            self.filename_transferring = ""
            return
        try:
            size_and_percentage, datarate_remaining = string_object.split("%")
            size_and_percentage = size_and_percentage.split(" ")
            # size = size_and_percentage[0]
            percentage = size_and_percentage[-1]
            self.transfer_progress = percentage
            # # For future development, useful for UI?
            # datarate_remaining = datarate_remaining.strip()
            # datarate_blank_remaining = datarate_remaining.split(" ")
            # datarate, remaining = datarate_blank_remaining[0], datarate_blank_remaining[-1]
            # print(f" -> size={size}, percent={percentage}, rate={datarate}, remain={remaining}")
            # return size, percentage, datarate, remaining
        except ValueError as e:
            self.flag_error(f"Error parsing {string_object}: {e}")

    # Longest wait for rsync output before re-checking whether it has exited
    RSYNC_POLL_TIMEOUT = 0.5

    def execute_rsync_command(self, cmd):
        """Execute rsync command through subprocess.

        Returns (bOK, errors, rc): bOK is False if rsync wrote to stderr, exited non-zero, or
        couldn't be run (rc is then None).
        """
        errors = []
        bOK = True
        rc = None
        proc = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # Published for stop_background_tasks() to kill
            self.proc = proc
            os.set_blocking(proc.stdout.fileno(), False)
            os.set_blocking(proc.stderr.fileno(), False)
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                selector.register(proc.stderr, selectors.EVENT_READ)
                while proc.poll() is None:
                    # Sleep until there is output (or timeout), instead of spinning
                    selector.select(timeout=self.RSYNC_POLL_TIMEOUT)
                    if self._read_rsync_lines(proc, errors):
                        bOK = False
            # Drain whatever was written between the last read and rsync exiting
            if self._read_rsync_lines(proc, errors):
                bOK = False
            rc = proc.returncode
            if rc != 0:
                bOK = False
        except Exception as e:
            bOK = False
            self.flag_error(f"rsync error, subprocess returned: {e}")
            if (proc is not None) and (proc.poll() is None):
                proc.kill()
                proc.wait()
            if proc is not None:
                rc = proc.returncode
        finally:
            # Delete subprocess handle after file(s) transfered
            self.proc = None
        return bOK, errors, rc

    def _read_rsync_lines(self, proc, errors):
        """Read all available rsync output; return True if any error lines were read."""
        error_read = False
        for error_line in iter(proc.stderr.readline, b''):
            if error_line is None:  # Non-blocking pipe, nothing (more) to read
                break
            error_read = True
            errors.append(self.parse_error_bytes(error_line))
        for output_line in iter(proc.stdout.readline, b''):
            if output_line is None:
                break
            self.parse_rsync_output(output_line)
        return error_read

    def parse_error_bytes(self, bytes_object):
        """Parse bytes object into string."""
        string_object = bytes_object.decode("utf-8")
        return string_object.strip()

    def set_local_dir(self, dir):
        """Set directory to receive HDF5 files."""
        self.local_dir = dir

    def set_files_to_archive(self, full_path):
        """Syntax of 'server:/path/to.h5' describing server and file to be queued."""
        try:
            server, file = full_path.split(":")
        except ValueError:
            error = f"Cannot parse '{full_path}', syntax should be 'server:/path/to.h5'"
            self.flag_error(error)
            raise ValueError(error)
        size_before = self.queue.qsize()
        try:
            self.queue.put(full_path)
        except OSError as e:
            # persistqueue adds the item in memory before saving the queue state to disk, so a
            # failure may or may not have queued it
            if self.queue.qsize() > size_before:
                self.flag_error(f"Queued {full_path} but couldn't save the queue in "
                                f"{self.queue_dir} ({e}); it will be lost if the archiver "
                                "restarts before transferring it")
                return
            error = f"Couldn't queue {full_path} in {self.queue_dir}: {e}"
            self.flag_error(error)
            raise ArchiverError(error)
        self.q_size = self.queue.qsize()
        logging.debug(f"Received server {server} file {file}. Queue is {self.q_size} file(s)")

    def map_virtual_datasets(self, filename):
        """Map real datasets into set of virtual datasets."""
        # Strip (incoming) path from filename
        file_without_path = os.path.basename(filename)
        # Prepend local path to filename
        filename = os.path.join(self.local_dir, file_without_path)
        # Determine all files with same prefix
        file_tokenised = filename.split(".h5")
        file_without_extension = file_tokenised[0]
        data_files = f"{file_without_extension}_*.h5"
        files_found = glob.glob(data_files)
        source_files = (sorted(files_found))
        num_sources = len(source_files)
        logging.debug(f"VDS found {num_sources} file(s), namely: {source_files}")
        if num_sources == 0:
            self.flag_error("Received meta data but no files containing real data")
            return -1
        dest_file = f'{filename}'
        # Extract metadata from first source file
        source_file = source_files[0]
        meta_data = self.extract_meta_data(source_file)
        if not isinstance(meta_data, tuple):
            # Error code (already flagged)
            return meta_data
        dataset_names, ps_dset, si_dset, ss_dset, num_datasets = meta_data

        logging.debug(f"first file contains: {dataset_names} dataset_names")

        # Determine 'pixel_spectra' dimensions
        if ps_dset is None:
            self.flag_error("Couldn't find 'pixel_spectra' dataset in first data file")
            return -1
        pixel_spectra_summed = np.zeros((ps_dset.shape[1], ps_dset.shape[2], ps_dset.shape[3]), dtype=ps_dset.dtype)

        # Determine 'summed_images' dimensions
        if si_dset is None:
            self.flag_error("Couldn't find 'summed_images' dataset in first data file")
            return -1
        summed_images_summed = np.zeros((si_dset.shape[1], si_dset.shape[2]), dtype=si_dset.dtype)

        # Determine 'summed_spectra' dimensions
        if ss_dset is None:
            self.flag_error("Couldn't find 'summed_spectra' dataset in first data file")
            return -1
        summed_spectra_summed = np.zeros((ss_dset.shape[1]), dtype=ss_dset.dtype)

        aggregated = self.aggregate_data_across_files(source_files, num_datasets, pixel_spectra_summed,
                                                      summed_images_summed, summed_spectra_summed)
        if not isinstance(aggregated, tuple):
            # Error code (already flagged)
            return aggregated
        vsources, pixel_spectra_summed, summed_images_summed, summed_spectra_summed, num_frames, dtype, inshape = \
            aggregated

        layout = []
        dataset_index = [0 for idx in range(num_datasets)]
        index = -1

        for dataset in dataset_names:  # Iterate through all datasets
            try:
                index += 1
                layout = self.build_virtual_layout(dataset, inshape, index, num_frames, dtype)
            except IndexError as e:
                self.flag_error(f"Couldn't create virtual layout for dataset '{dataset}': {e}")
                return -2
            # Map sources into layout
            try:
                self.map_sources_to_layout(dataset, index, num_frames, num_datasets, num_sources, vsources,
                                           layout, dataset_index)

                self.write_datasets_to_file(dest_file, dataset, dataset_names, index, layout,
                                            pixel_spectra_summed, summed_images_summed,
                                            summed_spectra_summed)
            except ValueError as e:
                self.flag_error(f"Couldn't map virtual dataset ({dataset}) into {dest_file}: {e}")
                return -3
            except BlockingIOError as e:
                self.flag_error(f"File {dest_file} is locked, couldn't write VDS: {e}")
                return -4
        logging.debug(f"VDS finished mapping virtual datasets into file {dest_file}")
        return 0

    def extract_meta_data(self, source_file):
        """Extracts metadata from source file."""
        dataset_names = []
        ps_dset = None
        si_dset = None
        ss_dset = None
        # MUST access .shape and .dtype to avoid later issues, ie
        # .shape -> RuntimeError: Unable to synchronously get dataspace (identifier is not of specified type)
        # .dtype -> ValueError: Invalid dataset identifier (identifier is not of specified type)

        # Open first file to check how many datasets
        try:
            with h5py.File(source_file) as file:
                num_datasets = len(file.keys())
                for dataset in file:  # Each dataset in current file
                    dataset_names.append(dataset)
                    if dataset == "pixel_spectra":
                        ps_dset = file[dataset]
                        _ = ps_dset.shape  # Leave
                        _ = ps_dset.dtype    # Leave
                    if dataset == "summed_images":
                        si_dset = file[dataset]
                        _ = si_dset.shape  # Leave
                        _ = si_dset.dtype    # Leave
                    if dataset == "summed_spectra":
                        ss_dset = file[dataset]
                        _ = ss_dset.shape  # Leave
                        _ = ss_dset.dtype    # Leave
        except OSError as e:
            self.flag_error(f"Error opening data file {source_file}: {e}")
            return -1
        return dataset_names, ps_dset, si_dset, ss_dset, num_datasets

    def build_virtual_layout(self, dataset, inshape, index, num_frames, dtype):
        """Build a virtual HDF5 layout for a dataset with the appropriate shape and dtype.

        Parameters
        ----------
        dataset : str
            Name of the dataset being processed. Determines the output shape calculation.
        inshape : list of tuples
            List of input shapes, where inshape[index] contains the shape tuple for the current dataset.
        index : int
            Index into the inshape and num_frames lists to identify the current dataset.
        num_frames : list of int
            List containing the number of frames for each dataset.
        dtype : list
            List of data types corresponding to each dataset.

        Returns
        -------
        h5py.VirtualLayout
            A virtual layout object configured with the calculated output shape and dtype.
        """
        if len(inshape[index]) == 2:
            n = 1
        else:
            n = 0
        if dataset == "spectra_bins":
            outshape = (inshape[index][1-n], inshape[index][2-n])
        elif dataset == "pixel_spectra":
            outshape = (num_frames[index], inshape[index][1],
                        inshape[index][2], inshape[index][3])
        else:
            outshape = (num_frames[index], inshape[index][1-n], inshape[index][2-n])
        return h5py.VirtualLayout(shape=outshape, dtype=dtype[index])

    def map_sources_to_layout(self, dataset, index, num_frames, num_datasets, num_sources, vsources, layout, dataset_index):
        """Map virtual sources to their corresponding positions in the layout array.

        This method distributes data from multiple virtual sources into a layout array
        based on the dataset type and frame indexing parameters.

        Args:
            dataset (str):
                The type of dataset being mapped.
            index (int):
                The current dataset index to process.
            num_frames (list):
                List containing the number of frames for each dataset.
            num_datasets (int):
                Total number of datasets.
            num_sources (int):
                Number of sources, used as stride for layout indexing.
            vsources (list):
                List of virtual sources containing data to be mapped.
            layout (ndarray):
                The target numpy array where data will be placed.
            dataset_index (list):
                List tracking the current index position for each dataset,
                incremented after each source is mapped.

        Returns:
            None: Modifies the layout array in-place.
        """
        for (idx, vsource) in enumerate(vsources):
            current_index = idx % num_datasets
            if current_index == index:
                temp_idx = dataset_index[current_index]

                if dataset == "spectra_bins":
                    layout[:, :] = vsource
                elif dataset == "pixel_spectra":
                    layout[temp_idx:num_frames[index]:num_sources, :, :, :] = vsource
                else:
                    layout[temp_idx:num_frames[index]:num_sources, :, :] = vsource
                dataset_index[current_index] += 1

    def write_datasets_to_file(self, dest_file, dataset, dataset_names, index, layout,
                               pixel_spectra_summed, summed_images_summed,
                               summed_spectra_summed):
        """Write datasets to an HDF5 file, handling virtual datasets and summed data.

        This method creates virtual datasets in an HDF5 file and replaces spectra with
        real datasets containing summed data. If a dataset with the same name already
        exists, it appends a timestamp prefix to avoid conflicts.

        Args:
            dest_file (str):
                Path to the destination HDF5 file.
            dataset (str):
                Type of dataset to write.
            dataset_names (list):
                List of dataset names to be created.
            index (int):
                Index into dataset_names to determine which dataset to create.
            layout (h5py.VirtualLayout):
                Virtual dataset layout to apply.
            pixel_spectra_summed (numpy.ndarray):
                Summed pixel spectra data to write
            summed_images_summed (numpy.ndarray):
                Summed images data to write
            summed_spectra_summed (numpy.ndarray):
                Summed spectra data to write

        Returns:
            None
        """
        with h5py.File(dest_file, 'a', libver='latest') as outfile:
            if dataset_names[index] in outfile.keys():
                # In case user tries to add datasets that already exist in destination file
                d = datetime.now()
                optional_dataset_prefix = f"{d.hour:02}" + ":" + f"{d.minute:02}" + ":" + f"{d.second:02}" + "/"
                amended_dataset_name = optional_dataset_prefix + dataset_names[index]
                msg = f"Dataset: '{dataset_names[index]}' already exist in HDF5 file"
                logging.warning(f"{msg};Amending dataset to '{amended_dataset_name}'")
                outfile.create_virtual_dataset(amended_dataset_name, layout)
            else:
                outfile.create_virtual_dataset(dataset_names[index], layout)
            if dataset == "pixel_spectra":
                del outfile["pixel_spectra"]
                # Write summed pixel_spectra as real dataset
                outfile.create_dataset("pixel_spectra", data=pixel_spectra_summed)
            elif dataset == "summed_images":
                del outfile["summed_images"]
                # Write summed summed_images as real dataset
                outfile.create_dataset("summed_images", data=summed_images_summed)
            elif dataset == "summed_spectra":
                del outfile["summed_spectra"]
                # Write summed summed_spectra as real dataset
                outfile.create_dataset("summed_spectra", data=summed_spectra_summed)

    def aggregate_data_across_files(self, source_files, num_datasets, pixel_spectra_summed,
                                    summed_images_summed, summed_spectra_summed):
        """Aggregate data across multiple HDF5 files.

        This method iterates through multiple HDF5 source files and aggregates their datasets.
        It accumulates data from pixel spectra, summed images, and summed spectra datasets,
        while tracking metadata about the aggregated data.

        Parameters
        ----------
        source_files : list
            List of paths to HDF5 files to aggregate data from.
        num_datasets : int
            Expected number of datasets in each file. Used for validation.
        pixel_spectra_summed : np.ndarray
            Accumulated pixel spectra data across files.
        summed_images_summed : np.ndarray
            Accumulated summed images data across files.
        summed_spectra_summed : np.ndarray
            Accumulated summed spectra data across files.

        Returns
        -------
        tuple
            A tuple containing:
            - vsources (list): List of h5py.VirtualSource objects for each dataset across files.
            - pixel_spectra_summed (np.ndarray): Updated accumulated pixel spectra.
            - summed_images_summed (np.ndarray): Updated accumulated summed images.
            - summed_spectra_summed (np.ndarray): Updated accumulated summed spectra.
            - num_frames (list): Number of frames for each dataset type.
            - dtype (list): Data types for each dataset.
            - inshape (list): Input shapes for each dataset.

        Returns
        -------
        int
            -2 if the number of datasets in a file does not match num_datasets (error condition).
        """
        vsources = []
        num_frames = [0 for idx in range(num_datasets)]
        dtype = [0 for idx in range(num_datasets)]
        inshape = [0 for idx in range(num_datasets)]
        for source in source_files:     # Go through all .h5 files
            with h5py.File(source) as file:     # Go through each file
                if num_datasets != len(file.keys()):
                    e = f"Expected {num_datasets} but {source} has {len(file.keys())} datasets"
                    self.flag_error(e)
                    return -2

                index = 0
                for dataset in file:  # Each dataset in current file
                    dset = file[dataset]

                    if dataset == "pixel_spectra":
                        pixel_spectra_summed = np.sum([pixel_spectra_summed, dset[0]], axis=0)
                    elif dataset == "summed_images":
                        summed_images_summed = np.sum([summed_images_summed, dset[0]], axis=0)
                    elif dataset == "summed_spectra":
                        summed_spectra_summed = np.sum([summed_spectra_summed, dset[0]], axis=0)

                    if dataset == "spectra_bins":
                        # 'spectra_bins' identical across files, need only one instance
                        num_frames[index] = 1
                    else:
                        num_frames[index] += dset.shape[0]

                    if not inshape[index]:
                        inshape[index] = dset.shape
                    if not dtype[index]:
                        dtype[index] = dset.dtype
                    else:
                        assert dset.dtype == dtype[index]

                    vsources.append(h5py.VirtualSource(source, dataset, shape=dset.shape))
                    index += 1
        return vsources, pixel_spectra_summed, summed_images_summed, summed_spectra_summed, num_frames, dtype, inshape

    # Data files are <prefix>_NNNNNN.h5 (odin-data FileWriter numbers them "%06zu")
    DATA_FILE_PATTERN = re.compile(r"_\d{6}\.h5$")

    def check_run_data_completed(self, file):
        """Checks whether all data files of current run archived.

        The meta data file, <prefix>.h5, is written (and queued) after the run's data files,
        <prefix>_NNNNNN.h5, so receiving it means the run is complete.
        """
        return self.DATA_FILE_PATTERN.search(os.path.basename(file)) is None

    def flag_error(self, message, e=None):
        """Log error message to parameter tree."""
        error_message = "{}".format(message)
        if e:
            error_message += ": {}".format(e)
        logging.error(error_message)
        timestamp = self.create_timestamp()
        # Append to errors_history list, nested list of timestamp, error message
        self.errors_history.append([timestamp, error_message])

    def flag_ok(self, message):
        """Log message to parameter tree."""
        ok_message = "{}".format(message)
        logging.debug(ok_message)
        timestamp = self.create_timestamp()
        # Append to log_messages list, nested list of timestamp, log message
        self.log_messages.append([timestamp, ok_message])
        self.limit_number_log_messages()

    def create_timestamp(self):
        """Returns timestamp of now."""
        return datetime.now(timezone.utc).astimezone().isoformat()

    def get_log_messages(self, last_message_timestamp):
        """This method gets the log messages that are appended to the log message deque by the
        log function, and adds them to the log_messages variable. If a last message timestamp is
        provided, it will only get the subsequent log messages if there are any, otherwise it will
        get all of the messages from the deque.
        """
        logs = []
        if self.last_message_timestamp != "":
            # Display any new message
            for index, (timestamp, log_message) in enumerate(self.errors_history):
                if timestamp > last_message_timestamp:
                    logs = self.errors_history[index:]
                    break
        else:
            logs = self.errors_history
            self.last_message_timestamp = self.create_timestamp()

        self.log_messages = [(str(timestamp), log_message) for timestamp, log_message in logs]
        self.limit_number_log_messages()

    def limit_number_log_messages(self):
        """Limit the number of log messages to a maximum of 40."""
        if len(self.log_messages) > 40:
            self.log_messages = self.log_messages[-40:]

    def get_server_uptime(self):
        """Get the uptime for the ODIN server.

        This method returns the current uptime for the ODIN server.
        """
        return time.time() - self.init_time

    def get(self, path):
        """Get the parameter tree.

        This method returns the parameter tree for use by clients via the Archiver adapter.

        :param path: path to retrieve from tree
        """
        return self.param_tree.get(path)

    def set(self, path, data):
        """Set parameters in the parameter tree.

        This method simply wraps underlying ParameterTree method so that an exceptions can be
        re-raised with an appropriate ArchiverError.

        :param path: path of parameter tree to set values for
        :param data: dictionary of new data values to set in the parameter tree
        """
        try:
            self.param_tree.set(path, data)
        except ParameterTreeError as e:
            raise ArchiverError(e)

    def cleanup(self):
        """Clean up the Archiver instance.

        This method stops the background tasks, allowing the adapter state to be cleaned up
        correctly.
        """
        logging.debug("Shutting down, cleanup called")
        self.stop_background_tasks()
